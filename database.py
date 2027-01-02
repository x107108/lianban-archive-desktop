"""Local archive. Only source-provided, date-checked records enter this database."""
from __future__ import annotations

import json
import math
import re
import sqlite3
import unicodedata
from bisect import bisect_right
from collections import Counter, defaultdict
from contextlib import nullcontext
from decimal import Decimal, InvalidOperation
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from functools import lru_cache
from urllib.parse import urlsplit

from pypinyin import Style, lazy_pinyin

import exchange_calendar
from relationships import stock_relationships, stock_pair_comparison, confirmed_suspensions, observed_runs
from provinces import PROVINCES, normalize_province
from shareholder_types import classify_holder

ROOT = Path(__file__).resolve().parent
DEFAULT_DB = ROOT / "data" / "archive.sqlite3"
STORAGE_CONFIG = ROOT / ".lianban-storage.json"
REQUEST_START = "2020-01-01"
REQUEST_END = "2026-10-14"
TZ = timezone(timedelta(hours=8))
NOTE_DATE_UNSET = object()


def local_db_path():
    if not STORAGE_CONFIG.exists():
        return DEFAULT_DB
    path = Path(json.loads(STORAGE_CONFIG.read_text(encoding="utf-8"))["directory"]) / DEFAULT_DB.name
    if not path.is_file():
        raise ValueError(f"设置中的档案数据库不可用：{path}")
    return path


def now_iso():
    return datetime.now(TZ).isoformat(timespec="seconds")


def connect_initialized(path):
    """Open a request's own connection after archive initialization."""
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.create_function("shareholder_type", 2, classify_holder, deterministic=True)
    return conn


def connect(path=DEFAULT_DB):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = connect_initialized(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS days (
            date TEXT PRIMARY KEY, status TEXT NOT NULL, source TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '', count INTEGER NOT NULL DEFAULT 0,
            fetched_at TEXT NOT NULL, raw_path TEXT
        );
        CREATE TABLE IF NOT EXISTS live_pools (
            date TEXT PRIMARY KEY, records_json TEXT NOT NULL, source TEXT NOT NULL,
            fetched_at TEXT NOT NULL, raw_path TEXT, note TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS abnormal_daily_snapshots (
            date TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT,
            PRIMARY KEY (date, kind)
        );
        CREATE TABLE IF NOT EXISTS stocks (
            code TEXT PRIMARY KEY, name TEXT NOT NULL, market TEXT NOT NULL,
            last_seen TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS events (
            date TEXT NOT NULL, code TEXT NOT NULL, name TEXT NOT NULL,
            market TEXT NOT NULL, industry TEXT, boards INTEGER NOT NULL,
            close REAL, pct_change REAL, turnover REAL,
            first_time TEXT, last_time TEXT, open_times INTEGER,
            limit_up_reason TEXT, source TEXT NOT NULL,
            PRIMARY KEY (date, code)
        );
        CREATE INDEX IF NOT EXISTS events_code_date ON events(code, date);
        CREATE INDEX IF NOT EXISTS events_runs ON events(code, date, boards, name);
        CREATE INDEX IF NOT EXISTS events_code_name ON events(code, name);
        CREATE TABLE IF NOT EXISTS convertible_bonds (
            bond_code TEXT PRIMARY KEY, stock_code TEXT NOT NULL, name TEXT NOT NULL,
            listed TEXT, delisted TEXT, expires TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS bonds_by_stock ON convertible_bonds(stock_code);
        CREATE TABLE IF NOT EXISTS stock_industries (
            code TEXT PRIMARY KEY, industry TEXT NOT NULL,
            industry_level2 TEXT NOT NULL, industry_level3 TEXT NOT NULL,
            industry_code TEXT NOT NULL, effective_from TEXT NOT NULL,
            source_updated_at TEXT NOT NULL, source TEXT NOT NULL, fetched_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS company_registrations (
            code TEXT PRIMARY KEY, province TEXT NOT NULL, city TEXT NOT NULL,
            location TEXT NOT NULL, address TEXT NOT NULL,
            source TEXT NOT NULL, fetched_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS stock_region_overrides (
            code TEXT PRIMARY KEY, province TEXT NOT NULL,
            extra_provinces_json TEXT NOT NULL DEFAULT '[]'
        );
        CREATE TABLE IF NOT EXISTS shareholder_profiles (
            code TEXT NOT NULL, scope TEXT NOT NULL, report_date TEXT,
            source TEXT NOT NULL, fetched_at TEXT NOT NULL,
            ratio_checked INTEGER NOT NULL DEFAULT 0,
            shares_checked INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(code,scope)
        );
        CREATE TABLE IF NOT EXISTS stock_shareholders (
            code TEXT NOT NULL, scope TEXT NOT NULL, holder_key TEXT NOT NULL,
            holder_name TEXT NOT NULL, holder_type TEXT NOT NULL, report_date TEXT NOT NULL,
            holding_ratio REAL, holding_shares INTEGER, holder_id TEXT,
            PRIMARY KEY(code,scope,holder_key)
        );
        CREATE INDEX IF NOT EXISTS shareholders_holder ON stock_shareholders(holder_key,code);
        CREATE TABLE IF NOT EXISTS stock_control_profiles (
            code TEXT PRIMARY KEY, source TEXT NOT NULL, fetched_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS stock_control_owners (
            code TEXT NOT NULL, kind TEXT NOT NULL, holder_key TEXT NOT NULL,
            holder_name TEXT NOT NULL, holder_type TEXT NOT NULL, via_name TEXT NOT NULL,
            source_url TEXT NOT NULL, fetched_at TEXT NOT NULL, holder_id TEXT,
            PRIMARY KEY(code,kind,holder_key)
        );
        CREATE INDEX IF NOT EXISTS control_owners_holder ON stock_control_owners(holder_key,code);
        CREATE TABLE IF NOT EXISTS subsidiary_profiles (
            code TEXT PRIMARY KEY, disclosure_date TEXT, companies_json TEXT,
            source_url TEXT NOT NULL DEFAULT '', fetched_at TEXT,
            attempted_at TEXT NOT NULL, error TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS stock_tag_overrides (
            code TEXT PRIMARY KEY, tags_json TEXT, revision INTEGER NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS stock_tag_exclusions (
            code TEXT PRIMARY KEY, tags_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tag_aliases (
            tag_key TEXT PRIMARY KEY, name TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tag_nodes (
            tag_key TEXT PRIMARY KEY, name TEXT NOT NULL, parent_key TEXT
        );
        CREATE TABLE IF NOT EXISTS deleted_tags (
            tag_key TEXT PRIMARY KEY, name TEXT NOT NULL, deleted_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS stock_default_tags (
            code TEXT PRIMARY KEY, tags_json TEXT NOT NULL,
            ths_tags_json TEXT NOT NULL, cls_tags_json TEXT NOT NULL,
            source TEXT NOT NULL, fetched_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS stock_notes (
            code TEXT PRIMARY KEY, content TEXT NOT NULL, revision INTEGER NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tier_notes (
            date TEXT NOT NULL, direction TEXT NOT NULL, boards INTEGER NOT NULL, content TEXT NOT NULL,
            PRIMARY KEY(date, direction, boards)
        );
        CREATE TABLE IF NOT EXISTS first_board_notes (
            first_board_date TEXT NOT NULL, direction TEXT NOT NULL, content TEXT NOT NULL,
            PRIMARY KEY(first_board_date, direction)
        );
        CREATE TABLE IF NOT EXISTS stock_note_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL,
            occurred_at TEXT NOT NULL, content TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS stock_note_entries_code_time ON stock_note_entries(code,occurred_at DESC,id DESC);
        CREATE TABLE IF NOT EXISTS stock_note_options (
            entry_id INTEGER PRIMARY KEY, note_date TEXT, deleted_at TEXT
        );
        CREATE TABLE IF NOT EXISTS stock_blacklist (
            code TEXT PRIMARY KEY, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS suspension_days (
            date TEXT PRIMARY KEY, status TEXT NOT NULL, checked_at TEXT NOT NULL,
            fetched_at TEXT, source TEXT, raw_paths TEXT, error TEXT
        );
        CREATE TABLE IF NOT EXISTS suspension_records (
            date TEXT NOT NULL, code TEXT NOT NULL, name TEXT NOT NULL,
            start TEXT NOT NULL, end TEXT, resume TEXT, reason TEXT NOT NULL,
            full_day INTEGER NOT NULL, PRIMARY KEY(date,code)
        );
        CREATE TABLE IF NOT EXISTS verified_suspension_days (
            date TEXT NOT NULL, code TEXT NOT NULL, source TEXT NOT NULL,
            checked_at TEXT NOT NULL, PRIMARY KEY(date,code)
        );
        CREATE INDEX IF NOT EXISTS full_suspensions_by_stock ON suspension_records(code,date) WHERE full_day=1;
        CREATE INDEX IF NOT EXISTS verified_suspensions_by_stock ON verified_suspension_days(code,date);
        CREATE TABLE IF NOT EXISTS suspension_gap_checks (
            code TEXT NOT NULL, previous_date TEXT NOT NULL, next_date TEXT NOT NULL,
            status TEXT NOT NULL, checked_at TEXT NOT NULL, raw_paths TEXT NOT NULL,
            error TEXT, PRIMARY KEY(code,previous_date,next_date)
        );
    """)
    for table, columns in (("stock_shareholders", {"holding_ratio": "REAL", "holding_shares": "INTEGER", "holder_id": "TEXT"}),
                           ("stock_control_owners", {"holder_id": "TEXT"}),
                           ("shareholder_profiles", {"ratio_checked": "INTEGER NOT NULL DEFAULT 0",
                                                     "shares_checked": "INTEGER NOT NULL DEFAULT 0"}),
                           ("stock_region_overrides", {"extra_provinces_json": "TEXT NOT NULL DEFAULT '[]'"})):
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        for column, definition in columns.items():
            if column not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    conn.execute("CREATE INDEX IF NOT EXISTS shareholders_holder_id ON stock_shareholders(holder_id,code)")
    conn.execute("CREATE INDEX IF NOT EXISTS control_owners_holder_id ON stock_control_owners(holder_id,code)")
    if conn.execute("SELECT 1 FROM settings WHERE key='stock_note_history'").fetchone() is None:
        with conn:
            conn.execute("INSERT INTO stock_note_entries(code,occurred_at,content,updated_at) "
                         "SELECT n.code,n.updated_at,n.content,n.updated_at FROM stock_notes n "
                         "WHERE trim(n.content)<>'' AND NOT EXISTS (SELECT 1 FROM stock_note_entries e WHERE e.code=n.code)")
            conn.execute("INSERT OR IGNORE INTO settings VALUES ('stock_note_history','1')")
    if conn.execute("SELECT value FROM settings WHERE key='registration_storage'").fetchone() is None:
        conn.execute("PRAGMA secure_delete=ON")
        with conn:
            registrations = conn.execute("SELECT code,province FROM company_registrations").fetchall()
            conn.executemany("UPDATE company_registrations SET province=?,city='',location='',address='' WHERE code=?",
                             [(normalize_province(row["province"]), row["code"]) for row in registrations])
            conn.execute("UPDATE settings SET value='[]' WHERE key='registration_raw_paths'")
            conn.execute("INSERT OR IGNORE INTO settings VALUES ('registration_storage','\"province-only-v1\"')")
    if conn.execute("SELECT 1 FROM settings WHERE key='tag_name_storage'").fetchone() is None:
        from tag_management import migrate_detached_names
        migrate_detached_names(conn)
    if conn.execute("SELECT 1 FROM settings WHERE key='tag_deletion_storage'").fetchone() is None:
        from tag_management import migrate_deleted_names
        migrate_deleted_names(conn)
    if conn.execute("SELECT 1 FROM settings WHERE key='first_board_note_storage'").fetchone() is None:
        migrate_tier_notes(conn, path)
    return conn


def set_settings(conn, **values):
    with conn:
        for key, value in values.items():
            conn.execute("INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         (key, json.dumps(value, ensure_ascii=False)))


def get_settings(conn):
    values = {r["key"]: json.loads(r["value"]) for r in conn.execute("SELECT * FROM settings")}
    values.setdefault("range_start", REQUEST_START)
    values.setdefault("range_end", REQUEST_END)
    values.setdefault("source", "免费公开涨停池")
    values.setdefault("scope_note", "数据范围以来源覆盖为准；未收录不等于未涨停。")
    values.setdefault("method_note", "连板数采用数据源字段；首板为 1。盘中触板不计为收盘涨停。")
    return values


DEFAULT_SITE_LINKS = {"author_url": "https://www.tgb.cn/blog/5894557", "feedback_url": ""}


def public_site_link(value):
    if not isinstance(value, str) or len(value) > 2048 or re.search(r"[\x00-\x20\x7f\\]", value):
        return ""
    try:
        parsed = urlsplit(value)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname or parsed.username is not None or parsed.password is not None:
            return ""
        parsed.port  # Reject malformed ports before publishing a link.
    except ValueError:
        return ""
    return value


def get_site_links(conn):
    row = conn.execute("SELECT value FROM settings WHERE key='site_links'").fetchone()
    try:
        links = json.loads(row["value"]) if row else {}
    except (TypeError, json.JSONDecodeError):
        links = {}
    if not isinstance(links, dict):
        links = {}
    return {"links": {key: public_site_link(links.get(key, default)) for key, default in DEFAULT_SITE_LINKS.items()}}


def get_announcement(conn):
    """Public display fields only; disabled drafts never leave the database."""
    row = conn.execute("SELECT value FROM settings WHERE key='site_announcement'").fetchone()
    try:
        notice = json.loads(row["value"]) if row else {}
    except (TypeError, json.JSONDecodeError):
        notice = {}
    if not isinstance(notice, dict):
        notice = {}
    content = notice.get("content")
    enabled = notice.get("enabled") is True and isinstance(content, str) and bool(content.strip())
    title = notice.get("title")
    revision = notice.get("revision")
    updated_at = notice.get("updated_at")
    return {"announcement": {"title": title[:120] if enabled and isinstance(title, str) else "",
                             "content": content[:20000] if enabled else "", "enabled": enabled,
                             "revision": revision if type(revision) is int and revision >= 0 else 0,
                             "updated_at": updated_at[:64] if isinstance(updated_at, str) else None}}


def bump_suspension_revision(conn):
    conn.execute("INSERT INTO settings VALUES ('suspension_revision','1') ON CONFLICT(key) "
                 "DO UPDATE SET value=CAST(CAST(value AS INTEGER)+1 AS TEXT)")


def save_suspensions(conn, day, records, source, raw_paths):
    now = now_iso()
    with conn:
        conn.execute("DELETE FROM suspension_records WHERE date=?", (day,))
        for row in records:
            conn.execute("INSERT INTO suspension_records VALUES (?,?,?,?,?,?,?,?)",
                         (day, row["code"], row["name"], row["start"], row["end"], row["resume"], row["reason"], int(row["full_day"])))
        conn.execute("INSERT INTO suspension_days VALUES (?,'ok',?,?,?,?,NULL) ON CONFLICT(date) DO UPDATE SET "
                     "status='ok',checked_at=excluded.checked_at,fetched_at=excluded.fetched_at,source=excluded.source,"
                     "raw_paths=excluded.raw_paths,error=NULL", (day, now, now, source, json.dumps(raw_paths)))
        bump_suspension_revision(conn)


def suspended_leaders(conn, day, *, settings=None):
    if settings is None:
        settings = get_settings(conn)
    calendar = sorted(set(settings.get("calendar_dates", [])) | {r[0] for r in conn.execute("SELECT date FROM days WHERE status='ok'")})
    result = []
    for suspension in conn.execute("SELECT * FROM suspension_records WHERE date=? AND full_day=1", (day,)):
        start_day = suspension["start"][:10]
        previous = next((d for d in reversed(calendar) if d < start_day), None)
        if not previous:
            continue
        event = conn.execute("SELECT * FROM events WHERE code=? AND date=? AND boards>=2", (suspension["code"], previous)).fetchone()
        # Never carry an old peak past a later traded day or into the actual pool.
        intervening = conn.execute("SELECT 1 FROM events WHERE code=? AND date>? AND date<=? LIMIT 1",
                                   (suspension["code"], previous, day)).fetchone()
        previous_day = conn.execute("SELECT status FROM days WHERE date=?", (previous,)).fetchone()
        if not event or intervening or not previous_day or previous_day[0] != "ok":
            continue
        result.append({**dict(event), "date": day, "suspended": True, "board_date": previous,
                       "suspension_start": start_day, "resume_date": suspension["resume"],
                       "suspension_reason": suspension["reason"]})
    enrich_industries(conn, result)
    return sorted(result, key=lambda row: (-row["boards"], row["code"]))


def save_industries(conn, records, source, fetched_at, raw_paths):
    """Commit a fully validated industry snapshot without editing event facts."""
    with conn:
        for row in records:
            conn.execute("INSERT INTO stock_industries VALUES (?,?,?,?,?,?,?,?,?) "
                         "ON CONFLICT(code) DO UPDATE SET industry=excluded.industry, "
                         "industry_level2=excluded.industry_level2, industry_level3=excluded.industry_level3, "
                         "industry_code=excluded.industry_code, effective_from=excluded.effective_from, "
                         "source_updated_at=excluded.source_updated_at, source=excluded.source, fetched_at=excluded.fetched_at",
                         (row["code"], row["industry"], row["industry_level2"], row["industry_level3"],
                          row["industry_code"], row["effective_from"], row["source_updated_at"], source, fetched_at))
        values = {"industry_status": "ok", "industry_source": source, "industry_fetched_at": fetched_at,
                  "industry_count": len(records), "industry_raw_paths": raw_paths, "industry_error": None}
        for key, value in values.items():
            conn.execute("INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         (key, json.dumps(value, ensure_ascii=False)))


def save_default_tags(conn, records, source):
    """Keep verified defaults separate from every user edit and historical fact."""
    with conn:
        for row in records:
            conn.execute("INSERT INTO stock_default_tags VALUES (?,?,?,?,?,?) ON CONFLICT(code) DO UPDATE SET "
                         "tags_json=excluded.tags_json,ths_tags_json=excluded.ths_tags_json,"
                         "cls_tags_json=excluded.cls_tags_json,source=excluded.source,fetched_at=excluded.fetched_at",
                         (row["code"], json.dumps(row["tags"], ensure_ascii=False),
                          json.dumps(row["ths_tags"], ensure_ascii=False), json.dumps(row["cls_tags"], ensure_ascii=False),
                          source, row["fetched_at"]))


def uses_concept_defaults(conn):
    mode = conn.execute("SELECT value FROM settings WHERE key='default_tag_mode'").fetchone()
    return bool(mode and json.loads(mode[0]) == "concept_intersection")


@lru_cache(maxsize=20000)
def _tag_list(raw):
    return tuple(json.loads(raw))


def default_tag_map(conn, codes, industries, *, merge_defaults=None):
    if merge_defaults is None:
        merge_defaults = uses_concept_defaults(conn)
    if not merge_defaults:
        defaults = {code: {"tags": [industry] if industry else [], "source": "申万一级行业", "fetched_at": None}
                for code, industry in industries.items()}
    else:
        defaults = {r["code"]: {"tags": _tag_list(r["tags_json"]), "source": r["source"], "fetched_at": r["fetched_at"]}
                    for r in conn.execute("SELECT code,tags_json,source,fetched_at FROM stock_default_tags WHERE code IN (" +
                                          ",".join("?" for _ in codes) + ")", codes)} if codes else {}
    aliases, deleted = get_tag_aliases(conn), get_deleted_tag_keys(conn)
    for profile in defaults.values():
        profile["tags"] = [tag for tag in profile["tags"] if tag.casefold() not in deleted
                           and aliases.get(tag.casefold(), tag).casefold() not in deleted]
    return defaults


def effective_stock_tags(custom, defaults, excluded=(), merge_defaults=False):
    """Keep user spellings/order first, then append distinct current defaults."""
    if not merge_defaults:
        return list(custom if custom is not None else defaults)
    hidden = {tag.casefold() for tag in excluded}
    result, seen = [], set()
    for tag in (custom or []):
        if tag.casefold() not in seen:
            result.append(tag)
            seen.add(tag.casefold())
    for tag in defaults:
        key = tag.casefold()
        if key not in hidden and key not in seen:
            result.append(tag)
            seen.add(key)
    return result


def get_tag_aliases(conn):
    return {r["tag_key"]: r["name"] for r in conn.execute("SELECT * FROM tag_aliases")}


def get_deleted_tag_keys(conn):
    """Suppress removed provider defaults; these keys never reserve user tag names."""
    return {row[0] for row in conn.execute("SELECT tag_key FROM deleted_tags")}


def named_stock_tags(tags, aliases, deleted=()):
    result, seen = [], set()
    for tag in tags:
        name = aliases.get(tag.casefold(), tag)
        if name.casefold() not in deleted and name.casefold() not in seen:
            result.append(name)
            seen.add(name.casefold())
    return result


def rewrite_tag_names(conn, names):
    """Materialize current names without reserving the previous spellings.

    Renamed default memberships become personal labels, with their original
    source names excluded on those stocks. Provider refreshes cannot undo the
    rename, while new uses of an old name stay independent. The caller owns
    the transaction and global revision; raw provider records stay intact.
    """
    industries = {r["code"]: r["industry"] for r in conn.execute("SELECT code,industry FROM stock_industries")}
    codes = [r[0] for r in conn.execute("SELECT code FROM stocks")]
    defaults = default_tag_map(conn, codes, industries)
    overrides = {r["code"]: r for r in conn.execute("SELECT * FROM stock_tag_overrides")}
    exclusions = {r["code"]: json.loads(r["tags_json"]) for r in conn.execute("SELECT * FROM stock_tag_exclusions")}
    merge = get_settings(conn).get("default_tag_mode") == "concept_intersection"
    for code in codes:
        override = overrides.get(code)
        custom = json.loads(override["tags_json"]) if override and override["tags_json"] is not None else None
        source = defaults.get(code, {}).get("tags", [])
        hidden = exclusions.get(code, [])
        updated = named_stock_tags(custom, names) if custom is not None else None
        excluded = list(hidden)
        if merge:
            hidden_keys = {tag.casefold() for tag in hidden}
            for tag in source:
                target = names.get(tag.casefold(), tag)
                if target != tag:
                    if tag.casefold() not in hidden_keys:
                        updated = named_stock_tags((updated or []) + [target], {})
                    if tag.casefold() not in {name.casefold() for name in excluded}:
                        excluded.append(tag)
        elif custom is None and named_stock_tags(source, names) != source:
            updated = named_stock_tags(source, names)
        if updated == custom and excluded == hidden:
            continue
        conn.execute("INSERT INTO stock_tag_overrides VALUES (?,?,?,?) ON CONFLICT(code) DO UPDATE SET tags_json=excluded.tags_json,revision=excluded.revision,updated_at=excluded.updated_at",
                     (code, json.dumps(updated, ensure_ascii=False) if updated is not None else None,
                      (override["revision"] if override else 0) + 1, now_iso()))
        conn.execute("INSERT INTO stock_tag_exclusions VALUES (?,?) ON CONFLICT(code) DO UPDATE SET tags_json=excluded.tags_json",
                     (code, json.dumps(excluded, ensure_ascii=False)))


def remove_tag_assignments(conn, keys):
    """Remove deleted personal memberships and aliases inside the caller's transaction."""
    aliases = get_tag_aliases(conn)
    for row in conn.execute("SELECT * FROM stock_tag_overrides WHERE tags_json IS NOT NULL").fetchall():
        original = json.loads(row["tags_json"])
        remaining = [tag for tag in original if aliases.get(tag.casefold(), tag).casefold() not in keys]
        if remaining != original:
            conn.execute("UPDATE stock_tag_overrides SET tags_json=?,revision=revision+1,updated_at=? WHERE code=?",
                         (json.dumps(remaining, ensure_ascii=False), now_iso(), row["code"]))
    for row in conn.execute("SELECT * FROM stock_tag_exclusions").fetchall():
        original = json.loads(row["tags_json"])
        remaining = [tag for tag in original if aliases.get(tag.casefold(), tag).casefold() not in keys]
        if remaining != original:
            conn.execute("UPDATE stock_tag_exclusions SET tags_json=? WHERE code=?",
                         (json.dumps(remaining, ensure_ascii=False), row["code"]))
    for key, name in aliases.items():
        if key in keys or name.casefold() in keys:
            conn.execute("DELETE FROM tag_aliases WHERE tag_key=?", (key,))


def tag_alias_revision(conn):
    row = conn.execute("SELECT value FROM settings WHERE key='tag_alias_revision'").fetchone()
    return json.loads(row[0]) if row else 0


def _saved_provinces(first, extras):
    if first is None:
        return None
    return [first, *json.loads(extras)] if first else []


def enrich_industries(conn, rows, *, as_of=None):
    codes = list({row["code"] for row in rows})
    if not codes:
        return rows
    bonds = {}
    for bond in conn.execute("SELECT stock_code,listed,delisted,expires FROM convertible_bonds WHERE stock_code IN (" + ",".join("?" for _ in codes) + ")", codes):
        bonds.setdefault(bond["stock_code"], []).append(bond)
    today = datetime.now(TZ).date().isoformat()
    for row in rows:
        day = as_of or row.get("date") or today
        row["has_convertible_bond"] = any(bond["listed"] and bond["listed"] <= day < min(bond["delisted"] or bond["expires"], bond["expires"])
                                           for bond in bonds.get(row["code"], []))
    industries = {r["code"]: r for r in conn.execute(
        "SELECT code,industry,source,fetched_at,effective_from FROM stock_industries WHERE code IN (" + ",".join("?" for _ in codes) + ")", codes)}
    for row in rows:
        current = industries.get(row["code"])
        if current:
            row.update(industry=current["industry"], industry_source=current["source"],
                       industry_as_of=current["fetched_at"], industry_effective_from=current["effective_from"])
    enrich_provinces(conn, rows, codes)
    enrich_stock_tags(conn, rows, codes)
    notes = {r["code"]: r["content"] for r in conn.execute(
        "SELECT code,content FROM stock_notes WHERE code IN (" + ",".join("?" for _ in codes) + ")", codes)}
    note_counts = {r["code"]: r["total"] for r in conn.execute(
        "SELECT e.code,COUNT(*) AS total FROM stock_note_entries e "
        "LEFT JOIN stock_note_options o ON o.entry_id=e.id "
        "WHERE o.deleted_at IS NULL AND e.code IN (" + ",".join("?" for _ in codes) + ") GROUP BY e.code", codes)}
    for row in rows:
        row["note"] = notes.get(row["code"], "")
        row["note_count"] = note_counts.get(row["code"], 0)
    return rows


def enrich_provinces(conn, rows, codes):
    registrations = {r["code"]: r for r in conn.execute(
        "SELECT code,province,source,fetched_at FROM company_registrations WHERE code IN (" + ",".join("?" for _ in codes) + ")", codes)}
    province_overrides = {code: _saved_provinces(province, extras) for code, province, extras in conn.execute(
        "SELECT code,province,extra_provinces_json FROM stock_region_overrides WHERE code IN ("
        + ",".join("?" for _ in codes) + ")", codes)}
    for row in rows:
        registration = registrations.get(row["code"])
        overrides = province_overrides.get(row["code"])
        if overrides is not None:
            row.update(registered_province=overrides[0] if overrides else None, registered_provinces=overrides,
                       registration_source="手动设置", registration_as_of=None)
        elif registration:
            row.update(registered_province=registration["province"],
                       registered_provinces=[registration["province"]] if registration["province"] else [],
                       registration_source=registration["source"], registration_as_of=registration["fetched_at"])
        else:
            row["registered_provinces"] = []


def enrich_stock_tags(conn, rows, codes, *, details=True):
    overrides = {r["code"]: r for r in conn.execute(
        "SELECT code,tags_json,revision FROM stock_tag_overrides WHERE code IN (" + ",".join("?" for _ in codes) + ")", codes)}
    merge_defaults = uses_concept_defaults(conn)
    defaults = default_tag_map(conn, codes, {row["code"]: row.get("industry") for row in rows},
                               merge_defaults=merge_defaults)
    exclusions = {r["code"]: _tag_list(r["tags_json"]) for r in conn.execute(
        "SELECT * FROM stock_tag_exclusions WHERE code IN (" + ",".join("?" for _ in codes) + ")", codes)}
    aliases = get_tag_aliases(conn)
    for row in rows:
        override = overrides.get(row["code"])
        customized = bool(override and override["tags_json"] is not None)
        default = defaults.get(row["code"], {})
        custom = _tag_list(override["tags_json"]) if customized else None
        row["tags"] = named_stock_tags(effective_stock_tags(custom, default.get("tags", []), exclusions.get(row["code"], []), merge_defaults), aliases)
        if details:
            row.update(source_tags=named_stock_tags(default.get("tags", []), aliases), tags_source=default.get("source"),
                       tags_as_of=default.get("fetched_at"),
                       tags_customized=customized, tags_revision=override["revision"] if override else 0)


class TagConflictError(ValueError):
    pass


def get_stock_tags(conn, code):
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
        raise ValueError("请输入六位股票代码")
    stock = conn.execute(
        "SELECT s.name,r.province AS source_province,o.province,o.extra_provinces_json FROM stocks s "
        "LEFT JOIN company_registrations r ON r.code=s.code LEFT JOIN stock_region_overrides o ON o.code=s.code "
        "WHERE s.code=?", (code,)).fetchone()
    if stock is None:
        raise ValueError("这只股票尚未收录")
    industry = conn.execute("SELECT industry FROM stock_industries WHERE code=?", (code,)).fetchone()
    source_tag = industry[0] if industry else None
    default = default_tag_map(conn, [code], {code: source_tag}).get(code, {})
    source_tags = default.get("tags", [])
    override = conn.execute("SELECT * FROM stock_tag_overrides WHERE code=?", (code,)).fetchone()
    customized = bool(override and override["tags_json"] is not None)
    custom_tags = json.loads(override["tags_json"]) if customized else []
    hidden = conn.execute("SELECT tags_json FROM stock_tag_exclusions WHERE code=?", (code,)).fetchone()
    excluded = json.loads(hidden[0]) if hidden else []
    merge_defaults = get_settings(conn).get("default_tag_mode") == "concept_intersection"
    aliases = get_tag_aliases(conn)
    source_province = stock["source_province"] or None
    province_overrides = _saved_provinces(stock["province"], stock["extra_provinces_json"])
    effective_provinces = province_overrides
    if effective_provinces is None:
        effective_provinces = [source_province] if source_province else []
    return {"code": code, "name": stock["name"], "initials": stock_initials(stock["name"]), "source_tag": source_tag,
            "source_province": source_province, "province_override": province_overrides[0] if province_overrides else None,
            "registered_province": effective_provinces[0] if effective_provinces else None,
            "registered_provinces": effective_provinces, "province_overrides": province_overrides,
            "province_options": list(PROVINCES),
            "source_tags": named_stock_tags(source_tags, aliases), "tags_source": default.get("source"), "tags_as_of": default.get("fetched_at"),
            "custom_tags": named_stock_tags(custom_tags, aliases), "excluded_tags": excluded, "merge_defaults": merge_defaults,
            "tag_alias_revision": tag_alias_revision(conn),
            "tags": named_stock_tags(effective_stock_tags(custom_tags if customized else None, source_tags, excluded, merge_defaults), aliases),
            "customized": customized, "revision": override["revision"] if override else 0,
            "blacklisted": conn.execute("SELECT 1 FROM stock_blacklist WHERE code=?", (code,)).fetchone() is not None}


def save_stock_region_overrides(conn, code, provinces, previous):
    """Write the ordered province list in the caller's stock edit transaction."""
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
        raise ValueError("请输入六位股票代码")
    for values, error in ((provinces, "请选择有效且不重复的省级地区"),
                          (previous, "地区编辑状态无效，请重新打开编辑窗口")):
        if values is not None and (not isinstance(values, list) or any(value not in PROVINCES for value in values)
                                   or len(set(values)) != len(values)):
            raise ValueError(error)
    if provinces == []:
        raise ValueError("请至少保留一个地址标签")
    current = conn.execute("SELECT o.province,o.extra_provinces_json,r.province AS source_province FROM stocks s "
                           "LEFT JOIN stock_region_overrides o ON o.code=s.code "
                           "LEFT JOIN company_registrations r ON r.code=s.code "
                           "WHERE s.code=?", (code,)).fetchone()
    if current is None:
        raise ValueError("这只股票尚未收录")
    if _saved_provinces(current["province"], current["extra_provinces_json"]) != previous:
        raise TagConflictError("地区已在其他窗口修改，请重新打开后编辑")
    if provinces == previous:
        return
    if provinces is None:
        if not current["source_province"]:
            raise ValueError("暂无自动获取的地区，请至少保留一个地址标签")
        conn.execute("DELETE FROM stock_region_overrides WHERE code=?", (code,))
    else:
        conn.execute("INSERT INTO stock_region_overrides(code,province,extra_provinces_json) VALUES (?,?,?) "
                     "ON CONFLICT(code) DO UPDATE SET province=excluded.province,extra_provinces_json=excluded.extra_provinces_json",
                     (code, provinces[0], json.dumps(provinces[1:], ensure_ascii=False)))


def save_stock_tags(conn, code, tags, revision, use_source=False, alias_revision=None, *, _commit=True):
    current = get_stock_tags(conn, code)
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 0:
        raise ValueError("标签版本无效，请重新打开编辑窗口")
    if revision != current["revision"]:
        raise TagConflictError("标签已在其他窗口修改，请重新打开后编辑")
    if alias_revision is not None and (type(alias_revision) is not int or alias_revision != current["tag_alias_revision"]):
        raise TagConflictError("标签已全局改名或合并，请重新打开标签窗口")
    if not isinstance(use_source, bool):
        raise ValueError("标签来源选项无效")
    limit = max(20, len(current["tags"]), len(current["source_tags"]) + (20 if current["merge_defaults"] else 0))
    if not isinstance(tags, list) or len(tags) > limit:
        raise ValueError(f"每只股票最多保留 {limit} 个标签")
    clean, seen = [], set()
    for tag in tags:
        if not isinstance(tag, str):
            raise ValueError("标签必须是文字")
        tag = tag.strip()
        if not tag or len(tag) > 30 or any(ord(char) < 32 or ord(char) == 127 for char in tag):
            raise ValueError("标签需为 1 至 30 个字符")
        key = tag.casefold()
        if key not in seen:
            seen.add(key)
            clean.append(tag)
    aliases = get_tag_aliases(conn)
    clean = named_stock_tags(clean, aliases)
    excluded = []
    if current["merge_defaults"] and not use_source:
        source = default_tag_map(conn, [code], {}).get(code, {}).get("tags", [])
        source_keys = {tag.casefold() for tag in current["source_tags"]}
        manual_keys = {tag.casefold() for tag in current["custom_tags"]}
        selected = {tag.casefold() for tag in clean}
        raw_source_keys = {tag.casefold() for tag in source}
        excluded = [tag for tag in current["excluded_tags"] if tag.casefold() not in raw_source_keys and aliases.get(tag.casefold(), tag).casefold() not in selected]
        excluded += [tag for tag in source if aliases.get(tag.casefold(), tag).casefold() not in selected]
        clean = [tag for tag in clean if tag.casefold() not in source_keys or tag.casefold() in manual_keys]
        if len(clean) > max(20, len(current["custom_tags"])):
            raise ValueError("每只股票最多添加 20 个自定义标签")
    payload = None if use_source else json.dumps(clean, ensure_ascii=False)
    with (conn if _commit else nullcontext()):
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        if tag_alias_revision(conn) != current["tag_alias_revision"]:
            raise TagConflictError("标签已全局改名或合并，请重新打开标签窗口")
        cursor = conn.execute("INSERT INTO stock_tag_overrides VALUES (?,?,?,?) "
                              "ON CONFLICT(code) DO UPDATE SET tags_json=excluded.tags_json, "
                              "revision=excluded.revision, updated_at=excluded.updated_at "
                              "WHERE stock_tag_overrides.revision=?",
                              (code, payload, revision + 1, now_iso(), revision))
        if cursor.rowcount != 1:
            raise TagConflictError("标签已在其他窗口修改，请重新打开后编辑")
        conn.execute("INSERT INTO stock_tag_exclusions VALUES (?,?) ON CONFLICT(code) DO UPDATE SET tags_json=excluded.tags_json",
                     (code, json.dumps(excluded, ensure_ascii=False)))
    return get_stock_tags(conn, code)


class NoteConflictError(ValueError):
    pass


def date_tier_notes(conn, day, direction, rows):
    dates = {row["first_board_date"] for row in rows if row.get("first_board_date")}
    shared = dict(conn.execute(
        "SELECT first_board_date,content FROM first_board_notes WHERE direction=? AND first_board_date IN ("
        + ",".join("?" for _ in dates) + ")", [direction, *dates])) if dates else {}
    legacy = dict(conn.execute("SELECT boards,content FROM tier_notes WHERE date=? AND direction=?", (day, direction)))
    return {"first_board_notes": shared, "tier_notes": legacy}


def legacy_first_board_date(conn, path, day, direction, boards):
    # Old notes have no stock/filter list. Every stock at that height must agree, including halted stocks.
    if direction == "up":
        from live_pool import snapshot
        pool = date_pool(conn, day, snapshot=snapshot(conn, day), include_sector=False)
        rows = [*pool["leader_pool"], *pool["suspended_rows"]]
    else:
        import limit_down
        rows = limit_down_view(conn, day, limit_down.snapshot(path, day, cache_only=True))["rows"]
    dates = {row.get("first_board_date") for row in rows if (row["boards"] or 0) == boards}
    return dates.pop() if len(dates) == 1 else None


def migrate_tier_notes(conn, path):
    with conn:
        if not conn.execute("INSERT OR IGNORE INTO settings VALUES ('first_board_note_storage','1')").rowcount:
            return
        for row in conn.execute("SELECT * FROM tier_notes ORDER BY date DESC,boards DESC").fetchall():
            day, direction, boards, content = row
            first = legacy_first_board_date(conn, path, day, direction, boards)
            if not first:
                continue
            conn.execute("INSERT OR IGNORE INTO first_board_notes VALUES (?,?,?)", (first, direction, content))
            saved = conn.execute("SELECT content FROM first_board_notes WHERE first_board_date=? AND direction=?",
                                 (first, direction)).fetchone()[0]
            if saved == content:
                conn.execute("DELETE FROM tier_notes WHERE date=? AND direction=? AND boards=?", (day, direction, boards))


def save_tier_note(conn, direction, content, *, first_board_date=None, day=None, boards=None, archive_path=None,
                   original=None):
    if direction not in ("up", "down"):
        raise ValueError("请选择涨停或跌停梯队")
    if not isinstance(content, str):
        raise ValueError("梯队备注必须是文字")
    content = content.replace("\r\n", "\n").replace("\r", "\n")
    if len(content) > 5000:
        raise ValueError("梯队备注最多 5000 个字符")
    if re.search(r"[\x00-\x09\x0b-\x1f\x7f]", content):
        raise ValueError("梯队备注包含不支持的控制字符")
    if not content.strip():
        content = ""
    with conn:
        if original is not None and not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        if first_board_date is None:
            if type(boards) is not int or not 0 <= boards <= 100:
                raise ValueError("梯队板数应为 0 至 100 的整数")
            current = conn.execute("SELECT content FROM tier_notes WHERE date=? AND direction=? AND boards=?",
                                   (day, direction, boards)).fetchone()
            # A legacy editor may keep typing after clearing its own row. Never
            # redirect that edit into the separate first-board review.
            if not current and original is None:
                first_board_date = legacy_first_board_date(conn, archive_path, day, direction, boards)
        elif original is not None:
            current = conn.execute("SELECT content FROM first_board_notes WHERE first_board_date=? AND direction=?",
                                   (first_board_date, direction)).fetchone()
        if original is not None and (current[0] if current else "") != original:
            raise NoteConflictError("备注已在其他窗口修改，请核对最新内容后再保存")
        if first_board_date is not None:
            if content:
                conn.execute("INSERT INTO first_board_notes VALUES (?,?,?) ON CONFLICT(first_board_date,direction) "
                             "DO UPDATE SET content=excluded.content", (first_board_date, direction, content))
            else:
                conn.execute("DELETE FROM first_board_notes WHERE first_board_date=? AND direction=?", (first_board_date, direction))
        elif content:
            conn.execute("INSERT INTO tier_notes (date,direction,boards,content) VALUES (?,?,?,?) "
                         "ON CONFLICT(date,direction,boards) DO UPDATE SET content=excluded.content", (day, direction, boards, content))
        else:
            conn.execute("DELETE FROM tier_notes WHERE date=? AND direction=? AND boards=?", (day, direction, boards))
    result = {"direction": direction, "content": content}
    if day is not None:
        result.update(date=day, boards=boards)
    if first_board_date is not None:
        result["first_board_date"] = first_board_date
    return result


def get_stock_note(conn, code):
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
        raise ValueError("请输入六位股票代码")
    stock = conn.execute("SELECT name FROM stocks WHERE code=?", (code,)).fetchone()
    if stock is None:
        raise ValueError("这只股票尚未收录")
    note = conn.execute("SELECT * FROM stock_notes WHERE code=?", (code,)).fetchone()
    entries = [dict(row) for row in conn.execute(
        "SELECT e.id,e.occurred_at,e.content,e.updated_at,COALESCE(o.note_date,substr(e.occurred_at,1,10)) AS note_date "
        "FROM stock_note_entries e LEFT JOIN stock_note_options o ON o.entry_id=e.id "
        "WHERE e.code=? AND o.deleted_at IS NULL ORDER BY e.occurred_at DESC,e.id DESC", (code,))]
    return {"code": code, "name": stock["name"], "content": note["content"] if note else "",
            "revision": note["revision"] if note else 0, "updated_at": note["updated_at"] if note else None,
            "entries": entries, "latest_entry_id": entries[0]["id"] if entries else None}


def note_timestamp(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2})?(?:Z|[+-][0-9]{2}:[0-9]{2})?", value):
        raise ValueError("请输入有效的备注时间")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return (stamp if stamp.tzinfo else stamp.replace(tzinfo=TZ)).astimezone(TZ).isoformat(timespec="seconds")
    except (ValueError, OverflowError):
        raise ValueError("请输入有效的备注时间") from None


def latest_stock_note_content(conn, code):
    latest = conn.execute("SELECT e.content FROM stock_note_entries e LEFT JOIN stock_note_options o ON o.entry_id=e.id "
                          "WHERE e.code=? AND o.deleted_at IS NULL ORDER BY e.occurred_at DESC,e.id DESC LIMIT 1", (code,)).fetchone()
    return latest["content"] if latest else ""


def save_stock_note(conn, code, content, revision, *, entry_id=None, occurred_at=None, new_entry=False, note_date=NOTE_DATE_UNSET):
    current = get_stock_note(conn, code)
    if type(revision) is not int or revision < 0:
        raise ValueError("备注版本无效，请重新打开备注窗口")
    if revision != current["revision"]:
        raise NoteConflictError("备注已在其他窗口修改；你的输入已保留，请重新读取后编辑")
    if not isinstance(content, str):
        raise ValueError("备注必须是文字")
    content = content.replace("\r\n", "\n").replace("\r", "\n")
    if len(content) > 5000:
        raise ValueError("备注最多 5000 个字符")
    if any(ord(char) < 32 and char not in "\n\t" or ord(char) == 127 for char in content):
        raise ValueError("备注包含不支持的控制字符")
    if not content.strip():
        content = ""
    if type(new_entry) is not bool or entry_id is not None and (type(entry_id) is not int or entry_id < 1):
        raise ValueError("备注时间节点无效，请重新打开备注窗口")
    if new_entry and entry_id is not None:
        raise ValueError("新增备注不能同时选择历史时间节点")
    selected = None
    if not new_entry:
        selected = next((entry for entry in current["entries"] if entry["id"] == entry_id), None) if entry_id is not None else next(iter(current["entries"]), None)
        if entry_id is not None and selected is None:
            raise ValueError("这条历史备注不存在，请重新打开备注窗口")
    stamp = note_timestamp(occurred_at) if occurred_at is not None else selected["occurred_at"] if selected else now_iso()
    if note_date is not NOTE_DATE_UNSET:
        note_date = "" if note_date is None else note_date
        if not isinstance(note_date, str) or note_date and not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", note_date):
            raise ValueError("备注日期应为年月日，也可以留空")
        if note_date:
            try:
                date.fromisoformat(note_date)
            except ValueError:
                raise ValueError("请输入有效的备注日期") from None
            if not selected or note_date != selected["occurred_at"][:10]:
                stamp = note_date + now_iso()[10:]
    updated_at = now_iso()
    with conn:
        cursor = conn.execute("INSERT INTO stock_notes VALUES (?,?,?,?) ON CONFLICT(code) DO UPDATE SET "
                              "content=excluded.content,revision=excluded.revision,updated_at=excluded.updated_at "
                              "WHERE stock_notes.revision=?", (code, current["content"], revision + 1, updated_at, revision))
        if cursor.rowcount != 1:
            raise NoteConflictError("备注已在其他窗口修改；你的输入已保留，请重新读取后编辑")
        if selected:
            conn.execute("UPDATE stock_note_entries SET content=?,occurred_at=?,updated_at=? WHERE id=? AND code=?",
                         (content, stamp, updated_at, selected["id"], code))
        else:
            inserted = conn.execute("INSERT INTO stock_note_entries(code,occurred_at,content,updated_at) VALUES (?,?,?,?)",
                                    (code, stamp, content, updated_at))
            entry_id = inserted.lastrowid
        if note_date is not NOTE_DATE_UNSET:
            conn.execute("INSERT INTO stock_note_options(entry_id,note_date) VALUES (?,?) "
                         "ON CONFLICT(entry_id) DO UPDATE SET note_date=excluded.note_date", (selected["id"] if selected else entry_id, note_date))
        conn.execute("UPDATE stock_notes SET content=? WHERE code=?", (latest_stock_note_content(conn, code), code))
        return get_stock_note(conn, code)


def change_stock_note_entry(conn, code, entry_id, revision, action):
    current = get_stock_note(conn, code)
    if type(revision) is not int or revision < 0:
        raise ValueError("备注版本无效，请重新打开备注窗口")
    if revision != current["revision"]:
        raise NoteConflictError("备注已在其他窗口修改；你的输入已保留，请重新读取后编辑")
    if action not in ("delete", "restore") or type(entry_id) is not int or entry_id < 1:
        raise ValueError("备注操作或时间节点无效")
    entry = conn.execute("SELECT e.id,o.deleted_at FROM stock_note_entries e LEFT JOIN stock_note_options o ON o.entry_id=e.id "
                         "WHERE e.id=? AND e.code=?", (entry_id, code)).fetchone()
    if entry is None or (action == "delete") == bool(entry["deleted_at"]):
        raise ValueError("这条备注的状态已变化，请重新读取后操作")
    with conn:
        cursor = conn.execute("UPDATE stock_notes SET revision=?,updated_at=? WHERE code=? AND revision=?",
                              (revision + 1, now_iso(), code, revision))
        if cursor.rowcount != 1:
            raise NoteConflictError("备注已在其他窗口修改；你的输入已保留，请重新读取后编辑")
        conn.execute("INSERT INTO stock_note_options(entry_id,deleted_at) VALUES (?,?) "
                     "ON CONFLICT(entry_id) DO UPDATE SET deleted_at=excluded.deleted_at", (entry_id, now_iso() if action == "delete" else None))
        conn.execute("UPDATE stock_notes SET content=? WHERE code=?", (latest_stock_note_content(conn, code), code))
        return get_stock_note(conn, code)


def get_blacklist(conn):
    rows = [dict(row) for row in conn.execute(
        "SELECT b.code,s.name,s.market,b.created_at FROM stock_blacklist b "
        "JOIN stocks s ON s.code=b.code ORDER BY b.created_at DESC,b.code")]
    for offset in range(0, len(rows), 500):
        enrich_industries(conn, rows[offset:offset + 500])
    return {"rows": rows, "total": len(rows)}


def save_blacklist(conn, code, action):
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
        raise ValueError("请输入六位股票代码")
    if action not in ("add", "remove"):
        raise ValueError("黑名单操作应为 add 或 remove")
    if conn.execute("SELECT 1 FROM stocks WHERE code=?", (code,)).fetchone() is None:
        raise ValueError("这只股票尚未收录，请从搜索结果中选择")
    with conn:
        if action == "add":
            cursor = conn.execute("INSERT INTO stock_blacklist(code,created_at) VALUES (?,?) "
                                  "ON CONFLICT(code) DO NOTHING", (code, now_iso()))
        else:
            cursor = conn.execute("DELETE FROM stock_blacklist WHERE code=?", (code,))
    return {**get_blacklist(conn), "code": code, "action": action, "changed": cursor.rowcount == 1}


def save_registrations(conn, records, source, fetched_at, raw_paths, requested_count):
    with conn:
        for row in records:
            province = normalize_province(row["province"])
            if not province:
                raise ValueError("注册省份无效")
            # Retain empty legacy columns for compatibility with existing archive copies.
            conn.execute("INSERT INTO company_registrations VALUES (?,?,?,?,?,?,?) "
                         "ON CONFLICT(code) DO UPDATE SET province=excluded.province, city=excluded.city, "
                         "location=excluded.location, address=excluded.address, source=excluded.source, fetched_at=excluded.fetched_at",
                         (row["code"], province, "", "", "", source, fetched_at))
        values = {"registration_status": "ok", "registration_source": source,
                  "registration_fetched_at": fetched_at, "registration_count": len(records),
                  "registration_requested": requested_count, "registration_raw_paths": [],
                  "registration_error": None}
        for key, value in values.items():
            conn.execute("INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         (key, json.dumps(value, ensure_ascii=False)))


@lru_cache(maxsize=8192)
def market_for(code):
    if code.startswith(("688", "689")):
        return "科创板"
    if code.startswith(("300", "301")):
        return "创业板"
    if code.startswith(("8", "4", "92")):
        return "北交所"
    return "沪市主板" if code.startswith("6") else "深市主板"


def validated_records(day, records, source):
    """Shared validation for confirmed facts and isolated provisional snapshots."""
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("日期必须是 YYYY-MM-DD")
    clean = []
    seen = set()
    for item in records:
        row = dict(item)
        code = str(row["code"])
        if len(code) != 6 or not code.isascii() or not code.isdigit():
            raise ValueError("股票代码必须是六位数字")
        if code in seen:
            raise ValueError("同一交易日有重复股票")
        seen.add(code)
        if row.get("date", day) != day:
            raise ValueError("数据返回日期与请求日期不一致")
        try:
            board_value = Decimal(str(row["boards"]))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError("连板数必须为正整数") from exc
        if not board_value.is_finite() or board_value != board_value.to_integral_value() or board_value < 1:
            raise ValueError("涨停池的连板数必须大于等于 1")
        if not isinstance(row.get("name"), str) or not row["name"].strip():
            raise ValueError("股票名称不能为空")
        for field in ("close", "pct_change", "turnover"):
            if row.get(field) is not None and not math.isfinite(float(row[field])):
                raise ValueError(f"{field} 不是有效数值")
        row.update(date=day, code=code, boards=int(board_value), source=source,
                   market=row.get("market") or market_for(code))
        clean.append(row)
    return clean


def save_day(conn, day, records, source, status="ok", note="", raw_path=None):
    """Validate an entire day before writing it; a failed fetch cannot erase a valid day."""
    if status not in {"ok", "empty", "failed", "unknown"}:
        raise ValueError("不支持的数据覆盖状态")
    if status != "ok" and records:
        raise ValueError("未确认日期的数据不能写入涨停档案")
    clean = validated_records(day, records, source)
    previous = conn.execute("SELECT status FROM days WHERE date=?", (day,)).fetchone()
    if status != "ok" and previous and previous["status"] == "ok":
        return False
    keys = ["date", "code", "name", "market", "industry", "boards", "close", "pct_change",
            "turnover", "first_time", "last_time", "open_times", "limit_up_reason", "source"]
    with conn:
        # The input is a full validated daily snapshot, so replace that day's facts atomically.
        # This changes database rows only; no filesystem paths are deleted.
        if status == "ok":
            conn.execute("DELETE FROM events WHERE date=?", (day,))
        for row in clean:
            conn.execute("INSERT INTO events (" + ",".join(keys) + ") VALUES (" + ",".join("?" for _ in keys) + ") "
                         "ON CONFLICT(date,code) DO UPDATE SET " + ",".join(f"{k}=excluded.{k}" for k in keys[2:]),
                         tuple(row.get(k) for k in keys))
            conn.execute("INSERT INTO stocks VALUES (?,?,?,?) ON CONFLICT(code) DO UPDATE SET "
                         "name=CASE WHEN excluded.last_seen >= stocks.last_seen THEN excluded.name ELSE stocks.name END, "
                         "market=excluded.market, last_seen=MAX(stocks.last_seen,excluded.last_seen)",
                         (row["code"], row["name"], row["market"], day))
        conn.execute("INSERT INTO days VALUES (?,?,?,?,?,?,?) ON CONFLICT(date) DO UPDATE SET "
                     "status=excluded.status, source=excluded.source, note=excluded.note, "
                     "count=excluded.count, fetched_at=excluded.fetched_at, raw_path=excluded.raw_path",
                     (day, status, source, note, len(clean), now_iso(), raw_path))
    return True


def archive_dates(conn, settings):
    return [r[0] for r in conn.execute(
        "SELECT date FROM days WHERE status='ok' AND date BETWEEN ? AND ? ORDER BY date",
        (settings["range_start"], settings["range_end"]))]


def meta(conn, *, include_settings=True):
    settings = get_settings(conn)
    settings.pop("site_links", None)  # Link configuration has its own public, filtered response.
    start, end = settings["range_start"], settings["range_end"]
    dates = archive_dates(conn, settings)
    # Aggregate in code order, looking up a company name once per stock rather than once per event.
    summary = conn.execute("""
        WITH observed AS (
            SELECT code, MAX(boards) highest, COUNT(*) observations
            FROM events INDEXED BY events_runs WHERE date BETWEEN ? AND ? GROUP BY code
        ), totals AS (
            SELECT COALESCE(SUM(observations),0) records, COUNT(*) stocks FROM observed
        ), examples AS (
            SELECT code,s.name,highest,observations FROM observed JOIN stocks s USING(code)
            ORDER BY highest DESC,observations DESC,code LIMIT 6
        )
        SELECT * FROM totals LEFT JOIN examples ON TRUE ORDER BY highest DESC,observations DESC,code
    """, (start, end)).fetchall()
    counts = summary[0]
    examples = [{field: row[field] for field in ("code", "name", "highest", "observations")}
                for row in summary if row["code"] is not None]
    attempts = Counter(r["status"] for r in conn.execute("SELECT status FROM days WHERE date BETWEEN ? AND ?", (start, end)))
    last = conn.execute("SELECT MAX(fetched_at) FROM days").fetchone()[0]
    archive_updated = conn.execute("SELECT MAX(fetched_at) FROM days WHERE status='ok'").fetchone()[0]
    latest_limit_ups = [dict(r) for r in conn.execute(
        "SELECT code,boards FROM events WHERE date=? ORDER BY code", (dates[-1],))] if dates else []
    return {**(settings if include_settings else {}), "latest_date": dates[-1] if dates else None, "dates": dates,
            "suspension_updating": conn.execute("SELECT COUNT(*) FROM suspension_days WHERE status='updating'").fetchone()[0],
            "available_start": dates[0] if dates else None, "available_end": dates[-1] if dates else None,
            "coverage": {"days": len(dates), "stocks": counts["stocks"], "records": counts["records"],
                         "status": settings.get("coverage_status", "partial"),
                         "note": settings.get("coverage_note", settings["scope_note"]), "attempts": dict(attempts)},
            "examples": examples, "updated_at": last, "archive_updated_at": archive_updated,
            "latest_limit_ups": latest_limit_ups}


@lru_cache(maxsize=20000)
def is_st_name(name):
    return bool(re.match(r"^\*?ST", re.sub(r"\s+", "", name).upper()))


def date_view(conn, day, min_boards=1, market="all", query="", exclude_st=False, boards=None, exclude_gem=False, *,
              exclude_star=False, exclude_bse=False, snapshot=None):
    if boards is not None and (isinstance(boards, bool) or not isinstance(boards, int) or not 1 <= boards <= 100):
        raise ValueError("连板数应为 1 至 100 的整数")
    result = date_pool(conn, day, market, query, exclude_st, exclude_gem,
                       exclude_star=exclude_star, exclude_bse=exclude_bse, snapshot=snapshot)
    return filter_date_boards(result, min_boards, boards)


def attach_first_board_dates(conn, day, rows, calendar, *, limit_down=False):
    if not rows:
        return
    halts = confirmed_suspensions(conn, [row["code"] for row in rows], day)
    if limit_down:
        # Infer native down streaks only from the exchange calendar. A live day can precede its calendar update.
        sessions = sorted(d for d in calendar if d < day)
        selected = date.fromisoformat(day)
        prior_session = exchange_calendar.on_or_before(selected - timedelta(days=1))
        covered = day in calendar or prior_session.isoformat() in sessions
        for row in rows:
            height = row["boards"]
            row["first_board_date"] = day if height == 1 else None
            if height and height > 1 and covered:
                tradable = [d for d in sessions if d not in halts[row["code"]]] + [day]
                if len(tradable) >= height:
                    row["first_board_date"] = tradable[-height]
        return
    coverage = {r["date"]: r["status"] for r in conn.execute("SELECT date,status FROM days WHERE date<=?", (day,))}
    sessions = sorted({d for d in calendar if d <= day} | {d for d, status in coverage.items() if status == "ok"} | {day})
    previous = sessions[-2] if len(sessions) >= 2 else None
    pending = []
    for row in rows:
        height, code = row["boards"], row["code"]
        row["first_board_date"] = day if height == 1 else None
        if height > 1 or previous in halts[code]:
            # A source can reset to 1 on reopening. Use the same verified cycle as stock details.
            pending.append(row)
    if not pending:
        return
    codes = [row["code"] for row in pending]
    prior = list(conn.execute(
        "SELECT date,code,name,boards FROM events WHERE code IN (" + ",".join("?" for _ in codes) + ") "
        "AND date<? ORDER BY code,date", [*codes, day]))
    # A provisional row participates as today's last observation, while a halted stock ends on board_date.
    observations = prior + [{**row, "date": day} for row in pending if not row.get("board_date")]
    latest = {run["code"]: run for run in observed_runs(observations, sessions, coverage, halts)}
    for row in pending:
        run = latest.get(row["code"])
        if run and run["start_known"] and run["dates"][-1]["date"] == row.get("board_date", day):
            row["first_board_date"] = run["dates"][0]["date"]
        else:
            row["first_board_date"] = None


def summary_token(conn, name):
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='summary_revisions'").fetchone():
        return conn.execute("SELECT token FROM summary_revisions WHERE name=?", (name,)).fetchone()[0]


# One set of historical first-board counts for the last filters, never a live pool.
_sector_history = (None, "", {})


def date_pool(conn, day, market="all", query="", exclude_st=False, exclude_gem=False, *,
              exclude_star=False, exclude_bse=False, snapshot=None, include_sector=True, sector_only=False):
    settings = get_settings(conn)
    market = {"sh": "沪市主板", "sz": "深市主板", "gem": "创业板", "star": "科创板", "bj": "北交所"}.get(market, market)
    coverage = conn.execute("SELECT * FROM days WHERE date=?", (day,)).fetchone()
    rows = [dict(r) for r in conn.execute("SELECT * FROM events WHERE date=? ORDER BY boards DESC,code", (day,))]
    if coverage and coverage["status"] == "ok":
        snapshot = None
    if snapshot:
        coverage = {"status": "provisional", "source": snapshot["source"], "note": snapshot["note"]}
        rows = sorted((dict(r) for r in snapshot["records"]), key=lambda r: (-r["boards"], r["code"]))
    excluded_markets = {name for name, active in (("创业板", exclude_gem), ("科创板", exclude_star), ("北交所", exclude_bse)) if active}

    def matches_filters(row):
        return ((market == "all" or row["market"] == market)
                and (not query or query.casefold() in (row["code"] + row["name"]).casefold())
                and (not exclude_st or not is_st_name(row["name"]))
                and (not excluded_markets or market_for(row["code"]) not in excluded_markets))

    rows = [r for r in rows if (not sector_only or r["boards"] == 1) and matches_filters(r)]
    concept_defaults = settings.get("default_tag_mode") == "concept_intersection"
    if sector_only and concept_defaults:
        enrich_stock_tags(conn, rows, [r["code"] for r in rows], details=False)
    else:
        enrich_industries(conn, rows, as_of=day)
    board_counts = Counter(r["boards"] for r in rows)
    available_total = len(rows)
    # Similarities use first boards independently of the detail list's board-height filter.
    first_board_codes = [r["code"] for r in rows if r["boards"] == 1]
    first_board_total = len(first_board_codes)
    similarity = {"current_total": first_board_total, "compared_days": conn.execute(
        "SELECT COUNT(*) FROM days WHERE status='ok' AND date BETWEEN ? AND ? AND date<?",
        (settings["range_start"], settings["range_end"], day)).fetchone()[0], "match": None}
    if first_board_codes and not sector_only:
        conn.create_function("is_st_name", 1, is_st_name, deterministic=True)
        match = conn.execute(
            "SELECT e.date,COUNT(*) common_count FROM events e JOIN days d ON d.date=e.date "
            "WHERE d.status='ok' AND e.boards=1 AND e.date BETWEEN ? AND ? AND e.date<? "
            "AND e.code IN (" + ",".join("?" for _ in first_board_codes) + ") "
            "AND (?=0 OR is_st_name(e.name)=0) "
            "GROUP BY e.date ORDER BY common_count DESC,e.date DESC LIMIT 1",
            (settings["range_start"], settings["range_end"], day, *first_board_codes, int(exclude_st))).fetchone()
        if match:
            similarity["match"] = {**dict(match), "similarity_pct": round(match["common_count"] / first_board_total * 100, 1)}
    # Keep the full day's tag cohorts when the visible rows select one height.
    tag_board_counts = {}
    sector_key = None
    if include_sector and concept_defaults and conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name='summary_revisions'").fetchone():
        revisions = tuple(r[0] for r in conn.execute("SELECT token FROM summary_revisions ORDER BY name"))
        sector_key = (revisions, market, query, exclude_st, exclude_gem, exclude_star, exclude_bse)
    from tag_management import hierarchy
    parents = {node["name"].casefold(): node["parent"] for node in hierarchy(conn) if node["parent"]}
    @lru_cache(maxsize=None)
    def root_tag(name):
        seen = set()
        while name.casefold() in parents and name.casefold() not in seen:
            seen.add(name.casefold())
            name = parents[name.casefold()]
        return name
    sector_counts = Counter()
    tagged_stocks = 0
    for row in rows:
        if row["boards"] == 1:
            sectors = {root_tag(tag).casefold() for tag in row["tags"]}
            sector_counts.update(sectors)
            tagged_stocks += bool(sectors)
        if sector_only:
            continue
        for tag in dict.fromkeys([*row["tags"], *(root_tag(tag) for tag in row["tags"])]):
            counts = tag_board_counts.setdefault(tag, {})
            height = str(row["boards"])
            counts[height] = counts.get(height, 0) + 1
    sector_similarity = {"current_total": len(sector_counts), "tagged_stocks": tagged_stocks,
                         "pool_total": first_board_total, "historical_days": similarity["compared_days"],
                         "compared_days": 0, "match": None}
    def historical_sectors():
        global _sector_history
        previous_key, cutoff, saved = _sector_history
        reuse = sector_key and previous_key == sector_key
        if reuse and day <= cutoff:
            return saved
        lower = max(settings["range_start"], cutoff) if reuse else settings["range_start"]
        # Group by stock before resolving tags. Concept defaults only depend on
        # the code, while industry defaults may vary between observations.
        history = defaultdict(lambda: defaultdict(list))
        for record in conn.execute(
            "SELECT code,name,market,industry,GROUP_CONCAT(date) dates FROM events WHERE boards=1 AND date IN ("
            "SELECT date FROM days WHERE status='ok' AND date BETWEEN ? AND ? AND date<?) "
            "GROUP BY code,name,market,industry",
            (lower, settings["range_end"], day)):
            if matches_filters(record):
                key = None if concept_defaults else record["industry"]
                history[key][record["code"]].extend(record["dates"].split(","))
        historical_counts = defaultdict(Counter)
        for industry, observations in history.items():
            profiles = [{"code": code, "industry": industry} for code in observations]
            if concept_defaults:
                enrich_stock_tags(conn, profiles, list(observations), details=False)
            else:
                enrich_industries(conn, profiles, as_of=day)
            for profile in profiles:
                sectors = {root_tag(tag).casefold() for tag in profile["tags"]}
                if sectors:
                    for historical_day in observations[profile["code"]]:
                        counts = historical_counts[historical_day]
                        for sector in sectors:
                            counts[sector] += 1
        totals = saved.copy() if reuse else {}
        totals.update((d, (counts, math.sqrt(sum(n * n for n in counts.values()))))
                      for d, counts in historical_counts.items())
        if sector_key:
            _sector_history = (sector_key, day, totals)
        return totals

    if include_sector and sector_counts:
        historical_counts = historical_sectors()
        current_norm = math.sqrt(sum(count * count for count in sector_counts.values()))
        best_rank = (0, "")
        for historical_day, (counts, norm) in historical_counts.items():
            if historical_day >= day:
                continue
            sector_similarity["compared_days"] += 1
            common = sector_counts.keys() & counts.keys()
            dot = sum(sector_counts[tag] * counts[tag] for tag in common)
            if not dot:
                continue
            score = min(1.0, dot / (current_norm * norm))
            # Resolve numerical equality before the date tie-break, while keeping
            # ranking much more precise than the displayed one-decimal percent.
            rank = (round(score, 12), historical_day)
            if rank > best_rank:
                best_rank = rank
                sector_similarity["match"] = {"date": historical_day,
                    "common_count": len(common), "similarity_pct": round(score * 100, 1)}
    if sector_only:
        return {"date": day, "data_status": coverage["status"] if coverage else "missing",
                "provisional": bool(snapshot), "sector_similarity": sector_similarity}
    suspended = [r for r in suspended_leaders(conn, day, settings=settings) if matches_filters(r)]
    attach_first_board_dates(conn, day, [*rows, *suspended], settings.get("calendar_dates", []))
    blacklist_codes = {r[0] for r in conn.execute("SELECT code FROM stock_blacklist")}
    for row in [*rows, *suspended]:
        row["blacklisted"] = row["code"] in blacklist_codes
        row["initials"] = stock_initials(row["name"])
    suspension_day = conn.execute("SELECT * FROM suspension_days WHERE date=?", (day,)).fetchone()
    note = settings["scope_note"]
    if not coverage:
        note = "该日期尚未收录。休市、数据缺失或接口不支持历史日期均可能导致无记录，不能据此判断没有涨停。"
    elif coverage["status"] == "failed":
        note = "该日期的来源数据暂未获取或未通过校验，正在自动重试。不能据此判断当天没有涨停。"
    elif coverage["status"] != "ok":
        note = coverage["note"] or "来源未返回可确认的该日数据，不能据此判断没有涨停。"
    return {"date": day, "coverage_note": note, "data_status": coverage["status"] if coverage else "missing",
            "provisional": bool(snapshot), "fetched_at": snapshot["fetched_at"] if snapshot else coverage["fetched_at"] if coverage else None,
            "source": coverage["source"] if coverage else None,
            "available_total": available_total,
            "historical_similarity": similarity,
            "sector_similarity": sector_similarity if include_sector else None,
            "leader_pool": rows,
            "tag_board_counts": tag_board_counts,
            "suspended_rows": suspended,
            "suspension_status": suspension_day["status"] if suspension_day else "unknown",
            "board_counts": [{"boards": k, "count": v} for k, v in sorted(board_counts.items())]}


def filter_date_boards(pool, minimum, boards):
    rows = [r for r in pool["leader_pool"] if r["boards"] >= minimum and (boards is None or r["boards"] == boards)]
    suspended = [r for r in pool["suspended_rows"] if r["boards"] >= minimum and (boards is None or r["boards"] == boards)]
    groups = Counter(r["boards"] for r in rows)
    return {**pool, "rows": rows, "selected_boards": boards, "suspended_rows": suspended,
            "trading_max_boards": max(groups, default=0),
            "stats": {"total": len(rows), "consecutive": sum(r["boards"] >= 2 for r in rows),
                                      "max_boards": max([*groups, *(r["boards"] for r in suspended)], default=0), "first_boards": groups.get(1, 0)},
            "groups": [{"boards": k, "count": v} for k, v in sorted(groups.items(), reverse=True)]}


def limit_down_view(conn, day, snapshot, *, exclude_st=False, exclude_gem=False, exclude_star=False, exclude_bse=False):
    rows = []
    for record in snapshot["records"]:
        code_market = market_for(record["code"])
        market = record.get("market") or code_market
        if ((exclude_st and is_st_name(record["name"])) or (exclude_gem and market == "创业板")
                or (exclude_star and code_market == "科创板") or (exclude_bse and code_market == "北交所")):
            continue
        rows.append({**record, "date": day, "market": market, "limit_down": True,
                     "first_time": record.get("first_time"), "last_time": record.get("last_time"),
                     "initials": stock_initials(record["name"])})
    enrich_industries(conn, rows, as_of=day)
    if rows:
        attach_first_board_dates(conn, day, rows, get_settings(conn).get("calendar_dates", []), limit_down=True)
        codes = [row["code"] for row in rows]
        known = {r[0] for r in conn.execute("SELECT code FROM stocks WHERE code IN (" + ",".join("?" for _ in codes) + ")", codes)}
        blacklist = {r[0] for r in conn.execute("SELECT code FROM stock_blacklist")}
        for row in rows:
            row.update(archived=row["code"] in known, blacklisted=row["code"] in blacklist)
    rows.sort(key=lambda row: (-(row["boards"] or 0), row["code"]))
    heights = Counter(row["boards"] for row in rows)
    unverified = heights.pop(None, 0)
    board_counts = [{"boards": height, "count": count} for height, count in sorted(heights.items())]
    groups = list(reversed(board_counts))
    if unverified:
        group = {"boards": None, "count": unverified}
        board_counts.append(group)
        groups.append(group)
    status = snapshot["status"]
    records_available = status in ("ok", "provisional", "closed", "partial") and snapshot.get("records_available", True)
    count = len(rows) if records_available else None
    return {"date": day, "data_status": status, "provisional": status == "provisional",
            "coverage_note": snapshot["note"], "source": snapshot["source"],
            "source_excludes_st": snapshot.get("source_excludes_st", False),
            "market_count": snapshot.get("market_count"), "records_available": records_available,
            "fetched_at": snapshot.get("fetched_at"), "stale": snapshot.get("stale", False), "rows": rows,
            "board_counts": board_counts, "groups": groups, "unverified_boards": unverified,
            "stats": {"total": count, "first_boards": heights[1],
                      "max_boards": max(heights, default=None if unverified or count is None else 0)}}


@lru_cache(maxsize=20000)
def stock_initials(name):
    letters = "".join(lazy_pinyin(unicodedata.normalize("NFKC", name), style=Style.FIRST_LETTER))
    return re.sub(r"[^A-Z0-9]", "", letters.upper())


# Keep just the old spellings between keystrokes. Live names and ordering
# still come from stocks, which can change last_seen without a new name.
_prior_names = (None, None)


def search_stocks(conn, query=""):
    global _prior_names
    query = query.strip()
    initials = re.sub(r"\s+", "", query).upper()
    use_initials = bool(re.fullmatch(r"[A-Z]+", initials))
    conn.create_function("stock_initials", 1, stock_initials, deterministic=True)
    token = summary_token(conn, "archive-meta")
    previous, names = _prior_names
    if not token or previous != token:
        names = conn.execute("""
            SELECT json_group_array(json_array(e.code,e.name))
            FROM (SELECT DISTINCT code,name FROM events) e
            JOIN stocks s USING(code) WHERE e.name<>s.name
        """).fetchone()[0]
        if token:
            _prior_names = (token, names)
    historical = "(SELECT json_extract(value,'$[0]') code,json_extract(value,'$[1]') name FROM json_each(?))"
    pattern = "%" + query + "%"
    if use_initials:
        rows = conn.execute("SELECT s.code,s.name,s.market FROM stocks s WHERE s.code LIKE ? OR s.name LIKE ? "
                            f"OR stock_initials(s.name) LIKE ? OR s.code IN (SELECT e.code FROM {historical} e WHERE "
                            "e.name LIKE ? OR stock_initials(e.name) LIKE ?) "
                            "ORDER BY CASE WHEN stock_initials(s.name)=? THEN 0 ELSE 1 END,s.last_seen DESC,s.code LIMIT 40",
                            (pattern, pattern, "%" + initials + "%", names, pattern, "%" + initials + "%", initials))
    else:
        rows = conn.execute("SELECT s.code,s.name,s.market FROM stocks s WHERE s.code LIKE ? OR s.name LIKE ? "
                            f"OR s.code IN (SELECT e.code FROM {historical} e WHERE e.name LIKE ?) "
                            "ORDER BY CASE WHEN s.code=? OR s.name=? THEN 0 ELSE 1 END,s.last_seen DESC,s.code LIMIT 40",
                            (pattern, pattern, names, pattern, query, query))
    return {"rows": [{**dict(r), "initials": stock_initials(r["name"])} for r in rows]}


def stock_view(conn, code, start, end, *, compact=False):
    settings = get_settings(conn)
    stock = conn.execute("SELECT code,name,market FROM stocks WHERE code=?", (code,)).fetchone()
    stock = dict(stock) if stock else {"code": code, "name": "尚未收录", "market": market_for(code)}
    stock["initials"] = stock_initials(stock["name"])
    blacklist_codes = {r[0] for r in conn.execute("SELECT code FROM stock_blacklist")}
    stock["blacklisted"] = code in blacklist_codes
    enrich_industries(conn, [stock])
    # Previous observations establish the first board, but later observations would leak future heights.
    all_rows = [dict(r) for r in conn.execute("SELECT * FROM events WHERE code=? AND date<=? ORDER BY date", (code, end))]
    available_dates = [r[0] for r in conn.execute("SELECT date FROM days WHERE status='ok' ORDER BY date")]
    # A never-fetched trading day is a gap too. Use the provider calendar when available.
    all_dates = sorted(set(settings.get("calendar_dates", []) + available_dates))
    suspended = confirmed_suspensions(conn, [code], end).get(code, set())
    attempted = {r["date"]: r["status"] for r in conn.execute("SELECT date,status FROM days")}
    cycles = [{"start": run["dates"][0]["date"], "end": run["dates"][-1]["date"],
               "boards": run["boards"], "dates": [r["date"] for r in run["dates"]],
               "start_known": run["start_known"], "suspension_dates": run["suspension_dates"]}
              for run in observed_runs(all_rows, all_dates, attempted, {code: suspended})]
    selected_dates = [d for d in all_dates if d <= end and d not in suspended]
    gaps = [d for d, status in attempted.items() if status != "ok" and d not in suspended]
    selected_available = [d for d in available_dates if d <= end]
    latest = selected_available[-1] if selected_available else None
    latest_traded = next((d for d in reversed(selected_available) if d not in suspended), None)
    row_by_date = {r["date"]: r for r in all_rows}
    visible_cycles = []
    for cycle in cycles:
        if cycle["end"] < start or cycle["start"] > end:
            continue
        cycle["ongoing"] = cycle["end"] == latest_traded
        pos = bisect_right(selected_dates, cycle["end"])
        next_day = selected_dates[pos] if pos < len(selected_dates) else None
        gap = next_day and (attempted.get(next_day) != "ok" or any(cycle["end"] < d <= next_day for d in gaps))
        next_row = row_by_date.get(next_day)
        cycle["end_known"] = bool(next_day and not gap and (next_row is None or next_row["boards"] == 1))
        cycle["clipped"] = cycle["start"] < start or cycle["end"] > end or not cycle["start_known"]
        if cycle["clipped"]:
            cycle["note"] = "含查询区间外记录，或首板日期未收录；该周期可能不完整。"
        if cycle.get("suspension_dates"):
            cycle["note"] = cycle.get("note", "") + "停牌期间不计涨停天数，复牌后连续涨停计入同一周期。"
        visible_cycles.append(cycle)
    rows = [r for r in all_rows if start <= r["date"] <= end]
    note = settings["scope_note"] + " 个股列表仅显示已收录的涨停日；空白不代表断板。"
    relations = stock_relationships(conn, code, start, end, settings, cycles=visible_cycles)
    competition = relations["competition"]
    peers = [*competition["wins"], *competition["losses"], *relations["cooccurrences"]["rows"]]
    for round_record in competition["rounds"]:
        row_by_date[round_record["date"]]["boards"] = round_record["boards"]
        peers.extend(round_record["wins"])
        peers.extend(round_record["losses"])
        peers.extend(round_record["cohort"])
    # Current company profiles are presentation metadata. Historical names,
    # cohort membership and win/loss evidence remain untouched.
    following_rows = [row for cycle in visible_cycles for row in cycle["following_day"]["rows"]]
    codes = {peer["code"] for peer in peers} | {row["code"] for row in following_rows}
    profiles = {symbol: {"code": symbol, "blacklisted": symbol in blacklist_codes} for symbol in sorted(codes)}
    enrich_industries(conn, list(profiles.values()))
    for peer in peers:
        if not compact:
            peer.update(profiles[peer["code"]])
        peer["initials"] = stock_initials(peer["name"])
    if not compact:
        # The extra day needs only the fields displayed on ladder cards.
        for row in following_rows:
            profile = profiles[row["code"]]
            row.update({key: profile[key] for key in ("tags", "tags_customized", "registered_provinces", "registered_province", "blacklisted")
                        if key in profile})
    return {"stock": stock, "range_start": start, "range_end": end, "as_of_date": latest,
            "stats": {"limit_days": len(rows), "max_boards": max((cycle["boards"] for cycle in visible_cycles), default=0), "cycles": len(visible_cycles)},
            "cycles": list(reversed(visible_cycles)), "rows": list(reversed(rows)), "coverage_note": note,
            "relationships": relations, **({"profiles": profiles} if compact else {})}

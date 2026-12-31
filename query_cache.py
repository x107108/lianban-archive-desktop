"""Rebuildable on-disk cache for the local HTTP service."""
from concurrent.futures import Future
from contextlib import closing
from functools import lru_cache
import hashlib
from pathlib import Path
import sqlite3
from threading import Lock
import zlib


def install_revisions(conn, *, minute=False, seal=False):
    """Track committed inputs, so today's ticker writes don't evict historical pages."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='query_revisions'").fetchone():
        return
    if seal:
        shared, dated = "", "seal_days"
    elif minute:
        shared = "universe universe_meta"
        dated = "sessions attempts session_context auctions seal_times free_float_history broken_pools " \
                "broken_detail_fallbacks seven_minutes seven_halts seven_openings closing_speed_days"
    else:
        shared = ("settings days stocks events convertible_bonds stock_industries company_registrations "
                  "stock_region_overrides shareholder_profiles "
                  "stock_shareholders subsidiary_profiles stock_control_profiles stock_control_owners stock_tag_overrides "
                  "stock_tag_exclusions tag_aliases tag_nodes deleted_tags stock_default_tags "
                  "stock_notes tier_notes first_board_notes stock_note_entries stock_note_options "
                  "stock_blacklist suspension_days suspension_records verified_suspension_days suspension_gap_checks")
        dated = "live_pools"
    inputs = dict.fromkeys(shared.split(), "''")
    inputs.update(dict.fromkeys(dated.split(), "{row}.date"))
    if minute:
        inputs.update(free_float_snapshots="{row}.stats_date", sector_cache="substr({row}.key,1,10)")
    sql = ["BEGIN IMMEDIATE",
           "CREATE TABLE IF NOT EXISTS query_revisions(day TEXT PRIMARY KEY, token BLOB NOT NULL)",
           "INSERT OR IGNORE INTO query_revisions VALUES ('',randomblob(16))"]
    for table, key in inputs.items():
        for op, row in (("INSERT", "NEW"), ("UPDATE", "NEW"), ("DELETE", "OLD")):
            when = ""
            if table == "settings":
                # Job progress belongs to /api/meta. Calendar dates, profile status
                # and the published facts still invalidate affected query results.
                when = (f" WHEN {row}.key NOT GLOB 'live_update_*' AND {row}.key NOT GLOB 'auto_update_*'"
                        f" AND {row}.key NOT IN ('calendar_raw_path','calendar_raw_paths','concept_completed',"
                        "'shareholder_completed','shareholder_pending','control_owner_completed','control_owner_pending')")
                if op == "UPDATE":
                    when += " AND OLD.value IS NOT NEW.value"
            days = [key.format(row=row)]
            if op == "UPDATE" and key != "''":
                days.append(key.format(row="OLD"))
            values = ",".join(f"({day},randomblob(16))" for day in days)
            sql.append(f"CREATE TRIGGER IF NOT EXISTS query_{table}_{op} AFTER {op} ON {table}{when} "
                       f"BEGIN INSERT INTO query_revisions VALUES {values} "
                       "ON CONFLICT(day) DO UPDATE SET token=excluded.token; END")
    conn.executescript(";\n".join(sql) + ";\nCOMMIT;")


def install_summary_revisions(conn):
    """Keep the two archive-wide scans independent of notes, quotes and job progress."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='summary_revisions'").fetchone():
        return
    sources = {
        "archive-meta": ("days events stocks suspension_days",
                         "'range_start','range_end','coverage_status','coverage_note','scope_note'"),
        "tag-catalog": ("stocks stock_industries stock_default_tags stock_tag_overrides stock_tag_exclusions "
                        "tag_aliases tag_nodes deleted_tags", "'default_tag_mode','tag_alias_revision'"),
    }
    sql = ["BEGIN IMMEDIATE", "CREATE TABLE IF NOT EXISTS summary_revisions(name TEXT PRIMARY KEY, token BLOB NOT NULL)"]
    for name, (tables, settings) in sources.items():
        sql.append(f"INSERT OR IGNORE INTO summary_revisions VALUES ('{name}',randomblob(16))")
        for table in [*tables.split(), "settings"]:
            for op, row in (("INSERT", "NEW"), ("UPDATE", "NEW"), ("DELETE", "OLD")):
                when = ""
                if table == "settings":
                    when = f" WHEN {row}.key IN ({settings})"
                elif table == "stocks" and op == "UPDATE":
                    when = " WHEN OLD.code IS NOT NEW.code"
                    if name == "archive-meta":
                        when += " OR OLD.name IS NOT NEW.name"
                sql.append(f'CREATE TRIGGER IF NOT EXISTS "{name}_{table}_{op}" AFTER {op} ON {table}{when} '
                           f"BEGIN UPDATE summary_revisions SET token=randomblob(16) WHERE name='{name}'; END")
    conn.executescript(";\n".join(sql) + ";\nCOMMIT;")


def file_signature(path):
    try:
        stat = path.stat()
        return stat.st_ino, stat.st_size, stat.st_mtime_ns
    except FileNotFoundError:
        return None


def source_revision(path, day):
    path = Path(path).resolve()
    stamp = file_signature(path)
    if not stamp:
        return None
    wal = file_signature(Path(str(path) + "-wal"))
    return _revision(path, stamp, wal if wal and wal[1] else None, day)


@lru_cache(maxsize=256)
def _revision(path, stamp, wal, day):
    # A single SQLite snapshot includes the global token and the selected day.
    # Interactive history also depends on earlier sessions (prices, float, etc.).
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='query_revisions'").fetchone():
            return None
        digest = hashlib.sha256()
        for token, in conn.execute("SELECT token FROM query_revisions WHERE day<=? ORDER BY day", (day,)):
            digest.update(token)
        return (digest.hexdigest(),)


class QueryCache:
    max_queries = 128
    max_query_bytes = 12 * 1024 * 1024

    def __init__(self, archive):
        archive = Path(archive).resolve()
        self.path = archive.with_name(archive.name + ".queries.sqlite3")
        self._inflight = {}
        self._lock = Lock()
        with closing(sqlite3.connect(self.path)) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("CREATE TABLE IF NOT EXISTS results (id INTEGER PRIMARY KEY, key TEXT UNIQUE, "
                         "revision TEXT NOT NULL, body BLOB NOT NULL, retained INTEGER NOT NULL)")
            conn.commit()

    def share_inflight(self, key, revision, compute):
        """Only identical requests wait for each other, never while holding the lock."""
        token = (key, revision)
        with self._lock:
            pending = self._inflight.get(token)
            if pending is None:
                self._inflight[token] = future = Future()
        if pending is not None:
            return pending.result()
        try:
            result = compute()
            future.set_result(result)
            return result
        except BaseException as exc:
            future.set_exception(exc)
            raise
        finally:
            with self._lock:
                del self._inflight[token]

    def get(self, key, revision):
        try:
            with closing(sqlite3.connect(self.path, timeout=0.2)) as conn:
                row = conn.execute("SELECT body FROM results WHERE key=? AND revision=?", (key, revision)).fetchone()
            return zlib.decompress(row[0]) if row else None
        except (sqlite3.Error, zlib.error):
            return None

    def get_many(self, keys, revision):
        """Read a batch of dated quotes in one SQLite snapshot."""
        placeholders = ",".join("?" for _ in keys)
        try:
            with closing(sqlite3.connect(self.path, timeout=0.2)) as conn:
                rows = conn.execute(f"SELECT key,body FROM results WHERE revision=? AND key IN ({placeholders})",
                                    (revision, *keys))
                return {key: zlib.decompress(body) for key, body in rows}
        except (sqlite3.Error, zlib.error):
            return {}

    def put(self, key, revision, body, *, retain=False):
        self.put_many({key: body}, revision, retain=retain)

    def put_many(self, entries, revision, *, retain=True):
        rows = [(key, revision, zlib.compress(body, level=1), retain) for key, body in entries.items()]
        if not retain and any(len(row[2]) > self.max_query_bytes for row in rows):
            return
        try:
            with closing(sqlite3.connect(self.path, timeout=0.2)) as conn, conn:
                # Only derived cache entries use NORMAL. The archive and notes keep their durability settings.
                conn.execute("PRAGMA synchronous=NORMAL")
                conn.executemany("INSERT OR REPLACE INTO results (key,revision,body,retained) VALUES (?,?,?,?)", rows)
                if not retain:
                    conn.execute("DELETE FROM results WHERE id IN (SELECT id FROM results WHERE retained=0 "
                                 "ORDER BY id DESC LIMIT -1 OFFSET ?)", (self.max_queries,))
        except sqlite3.Error:
            # Query results remain usable when the optional cache is busy or unwritable.
            pass

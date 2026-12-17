"""Rebuildable on-disk cache for the local HTTP service."""
from concurrent.futures import Future
from contextlib import closing
from pathlib import Path
import sqlite3
from threading import Lock
import zlib


class QueryCache:
    max_queries = 48
    max_query_bytes = 4 * 1024 * 1024

    def __init__(self, archive):
        archive = Path(archive).resolve()
        self.path = archive.with_name(archive.name + ".queries.sqlite3")
        self._inflight = {}
        self._lock = Lock()
        with closing(sqlite3.connect(self.path)) as conn:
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

    def put(self, key, revision, body, *, retain=False):
        compressed = zlib.compress(body, level=1)
        if not retain and len(compressed) > self.max_query_bytes:
            return
        try:
            with closing(sqlite3.connect(self.path, timeout=0.2)) as conn, conn:
                conn.execute("INSERT OR REPLACE INTO results (key,revision,body,retained) VALUES (?,?,?,?)",
                             (key, revision, compressed, retain))
                if not retain:
                    conn.execute("DELETE FROM results WHERE id IN (SELECT id FROM results WHERE retained=0 "
                                 "ORDER BY id DESC LIMIT -1 OFFSET ?)", (self.max_queries,))
        except sqlite3.Error:
            # Query results remain usable when the optional cache is busy or unwritable.
            pass

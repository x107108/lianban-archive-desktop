"""Write local sector exports and remember exactly which files the app owns."""

import hashlib
import os
import shutil
import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path, PureWindowsPath
from tempfile import mkstemp
from uuid import uuid4


def _matches(path, record):
    if path.resolve() != path or not path.is_file() or path.stat().st_size != record["size"]:
        return False
    return hashlib.sha256(path.read_bytes()).hexdigest() == record["digest"]


def _write_file(path, content):
    # Stage on the destination volume so a full disk cannot truncate an existing export.
    descriptor, temp_name = mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(descriptor, "wb") as staged:
            staged.write(content)
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            Path(temp_name).unlink()


def save_export(root, day, files, clear_history, *, state_dir):
    """Persist validated EBK entries in root/YYYY-MM-DD; return the visible result."""
    if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
        raise ValueError("交易日期必须为 YYYY-MM-DD。")
    root = Path(root).resolve(strict=True)
    destination = root / day
    if not root.is_dir() or destination.resolve() != destination:
        raise ValueError("导出目录无效，日期文件夹不能是链接。")
    # The HTTP boundary checks EBK bytes and duplicate names. Check path components
    # here as well since they are about to be used to construct filesystem paths.
    if not files or any(PureWindowsPath(item["name"]).name != item["name"] or
                        not item["name"].lower().endswith(".ebk") for item in files):
        raise ValueError("板块文件名无效。")
    key = hashlib.sha256(os.fsencode(os.path.normcase(str(root)))).hexdigest()[:24]
    state = Path(state_dir).resolve() / key
    if state.is_relative_to(destination):
        raise ValueError("日期文件夹不能包含导出记录，请更换导出位置。")
    state.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(state / "exports.sqlite3", timeout=30)) as db:
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE IF NOT EXISTS files (day TEXT, requested TEXT, name TEXT, size INTEGER,"
                   " digest TEXT, PRIMARY KEY(day,requested))")
        db.execute("CREATE TABLE IF NOT EXISTS created_days (day TEXT PRIMARY KEY)")
        db.execute("BEGIN IMMEDIATE")
        try:
            if not destination.exists():
                destination.mkdir()
                db.execute("INSERT OR IGNORE INTO created_days VALUES (?)", (day,))
            elif not destination.is_dir():
                raise ValueError("日期文件夹的位置已有同名文件，请更换导出位置。")

            requested = {item["name"].casefold() for item in files}
            for item in files:
                base = item["name"]
                slot = base.casefold()
                previous = db.execute("SELECT * FROM files WHERE day=? AND requested=?", (day, slot)).fetchone()
                name = previous["name"] if previous else base
                suffix = 1
                while True:
                    target = destination / name
                    owned = previous and previous["name"] == name and _matches(target, previous)
                    occupied = os.path.lexists(target) and not owned
                    if owned or (not occupied and (name.casefold() == slot or name.casefold() not in requested)):
                        break
                    suffix += 1
                    name = f"{Path(base).stem} ({suffix}).ebk"
                content = item["content"].encode("ascii")
                digest = hashlib.sha256(content).hexdigest()
                if not owned or previous["digest"] != digest:
                    _write_file(target, content)
                db.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?)", (day, slot, name, len(content), digest))

            if clear_history:
                # Only retire stale entries after every new file is safely in place.
                batch = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:8]
                for entry in db.execute("SELECT * FROM files").fetchall():
                    if entry["day"] == day and entry["requested"] in requested:
                        continue
                    old = root / entry["day"] / entry["name"]
                    if _matches(old, entry):
                        archive = state / "history" / batch / entry["day"] / entry["name"]
                        archive.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(old), str(archive))
                    db.execute("DELETE FROM files WHERE day=? AND requested=?", (entry["day"], entry["requested"]))
                for (old_day,) in db.execute("SELECT day FROM created_days WHERE day != ?", (day,)).fetchall():
                    old_dir = root / old_day
                    if old_dir.resolve() == old_dir and old_dir.is_dir() and not any(old_dir.iterdir()):
                        old_dir.rmdir()  # Only this exact, app-created empty directory.
                    db.execute("DELETE FROM created_days WHERE day=?", (old_day,))
        finally:
            # If a subsequent file is locked, a retry can reuse all completed files
            # and resume the moves without treating an earlier export as user data.
            db.commit()
    return {"directory": str(destination), "count": len(files)}

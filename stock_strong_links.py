"""Personal stock pairs and notes under the local archive's backup scope."""
from datetime import date
import re

import database as db
import intraday_timeline
import live_pool
import market_values
import shareholders


def install(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS stock_strong_links (
            low_code TEXT NOT NULL, high_code TEXT NOT NULL,
            PRIMARY KEY(low_code, high_code), CHECK(low_code < high_code)
        );
        CREATE INDEX IF NOT EXISTS strong_links_high_code ON stock_strong_links(high_code);
        CREATE TABLE IF NOT EXISTS stock_strong_link_notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            low_code TEXT NOT NULL, high_code TEXT NOT NULL, content TEXT NOT NULL,
            note_date TEXT NOT NULL, note_time TEXT NOT NULL, deleted_at TEXT,
            revision INTEGER NOT NULL DEFAULT 0, guide_code TEXT
        );
        CREATE INDEX IF NOT EXISTS strong_link_notes_pair ON stock_strong_link_notes(low_code, high_code, id DESC);
    """)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(stock_strong_link_notes)")}
    if "deleted_at" not in columns:
        conn.execute("ALTER TABLE stock_strong_link_notes ADD COLUMN deleted_at TEXT")
    if "revision" not in columns:
        conn.execute("ALTER TABLE stock_strong_link_notes ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")
    if "guide_code" not in columns:
        conn.execute("ALTER TABLE stock_strong_link_notes ADD COLUMN guide_code TEXT")


def check_stock(conn, code):
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
        raise ValueError("请输入六位股票代码")
    if not conn.execute("SELECT 1 FROM stocks WHERE code=?", (code,)).fetchone():
        raise ValueError("这只股票尚未收录")


def view(conn, code):
    check_stock(conn, code)
    return _view(conn, code)


def attach_cards(conn, archive_path, day, result):
    result["date"] = day
    rows = result["rows"]
    if not rows:
        return

    snapshot = live_pool.snapshot(conn, day)
    events = snapshot["records"] if snapshot else conn.execute(
        "SELECT code,industry,boards,first_time,close FROM events WHERE date=?", (day,))
    by_code = {event["code"]: dict(event) for event in events}
    limit_ups = []
    for row in rows:
        if event := by_code.get(row["code"]):
            row.update({key: event.get(key) for key in ("industry", "boards", "first_time", "close", "total_market_cap")})
            limit_ups.append(row)

    blacklisted = {code for code, in conn.execute("SELECT code FROM stock_blacklist")}
    for row in db.enrich_industries(conn, rows, as_of=day):
        row["blacklisted"] = row["code"] in blacklisted
        del row["note"], row["note_count"]  # The panel displays the pair's own notes.
    if limit_ups:
        intraday_timeline.enrich_seal_times(archive_path, day, limit_ups)
        market_values.attach_archived_total_caps(conn, archive_path, day, limit_ups)
        market_values.attach_detail_values(conn, archive_path, day, limit_ups)


def _note(code, guide_code, **fields):
    # "mutual" is distinct from six-digit stock codes and legacy NULL directions.
    if guide_code == "mutual":
        fields["direction"] = "mutual"
    elif guide_code is not None:
        fields["direction"] = "guide" if guide_code == code else "guided"
    return fields


def date_matches(conn, day):
    _, _, _, _, codes = shareholders.limit_ups_on_date(conn, day)
    result = {"date": day, "matches": {}}
    if not codes:
        return result

    # Only the peer must be in the day's full limit-up pool, independent of card filters.
    placeholders = ",".join("?" for _ in codes)
    for card, code, name, note_date, content, guide_code in conn.execute(f"""
            SELECT CASE WHEN p.low_code=s.code THEN p.high_code ELSE p.low_code END AS card,
                   s.code,s.name,n.note_date,n.content,n.guide_code
            FROM stocks s JOIN stock_strong_links p ON p.low_code=s.code OR p.high_code=s.code
            LEFT JOIN stock_strong_link_notes n ON (n.low_code,n.high_code)=(p.low_code,p.high_code)
                AND n.deleted_at IS NULL
            WHERE s.code IN ({placeholders}) ORDER BY card,s.code,n.id DESC""", tuple(codes)):
        peers = result["matches"].setdefault(card, [])
        if not peers or peers[-1]["code"] != code:
            peers.append({"code": code, "name": name, "notes": []})
        if content is not None:
            peers[-1]["notes"].append(_note(card, guide_code, note_date=note_date, content=content))
    return result


def _view(conn, code):
    rows = {}
    for row in conn.execute("""SELECT s.code,s.name,n.id,n.content,n.note_date,n.revision,n.guide_code
            FROM stock_strong_links p JOIN stocks s ON s.code=CASE WHEN p.low_code=? THEN p.high_code ELSE p.low_code END
            LEFT JOIN stock_strong_link_notes n ON (n.low_code,n.high_code)=(p.low_code,p.high_code)
                AND n.deleted_at IS NULL
            WHERE p.low_code=? OR p.high_code=? ORDER BY s.code,n.id DESC""", (code, code, code)):
        if row["code"] not in rows:
            rows[row["code"]] = {"code": row["code"], "name": row["name"],
                                 "initials": db.stock_initials(row["name"]), "notes": []}
        if row["id"] is not None:
            rows[row["code"]]["notes"].append(_note(code, row["guide_code"], id=row["id"], content=row["content"],
                                                      note_date=row["note_date"], revision=row["revision"]))
    return {"code": code, "rows": list(rows.values())}


def note_fields(data):
    adding = data["action"] == "add_note"
    content = data.get("content", "" if adding else None)
    if not isinstance(content, str):
        raise ValueError("关联备注内容应为文字")
    content = content.replace("\r\n", "\n").replace("\r", "\n")
    if len(content) > 5000:
        raise ValueError("备注最多 5000 个字符")
    if any(ord(char) < 32 and char not in "\n\t" or ord(char) == 127 for char in content):
        raise ValueError("备注包含不支持的控制字符")

    note_date = data.get("note_date")
    if note_date is None:
        note_date = ""
    try:
        if not isinstance(note_date, str) or (note_date and date.fromisoformat(note_date).isoformat() != note_date):
            raise ValueError
    except ValueError:
        raise ValueError("请选择有效的备注日期，也可以留空") from None
    guide_code = None
    if "direction" in data:
        direction = data["direction"]
        if direction == "mutual":
            guide_code = "mutual"
        elif direction in ("guide", "guided"):
            guide_code = data["code"] if direction == "guide" else data["peer_code"]
        else:
            raise ValueError("请选择指引、被指引或相互指引")
    elif adding and not content.strip():
        raise ValueError("请选择指引方向或填写关联备注")
    return content if content.strip() else "", note_date, guide_code


def mutate(conn, data):
    code, peer = data.get("code"), data.get("peer_code")
    check_stock(conn, code)
    check_stock(conn, peer)
    if code == peer:
        raise ValueError("不能将股票添加为自己的强关联")
    pair = tuple(sorted((code, peer)))
    action = data.get("action")
    if action not in ("add", "remove", "add_note", "update_note", "delete_note", "restore_note"):
        raise ValueError("强关联操作无效")

    with conn:
        if action == "add":
            conn.execute("INSERT INTO stock_strong_links VALUES (?,?) ON CONFLICT DO NOTHING", pair)
        elif action == "remove":
            # Confirm exactly the visible notes the user reviewed, under the same write lock.
            conn.execute("BEGIN IMMEDIATE")
            versions = [list(row) for row in conn.execute("""SELECT id,revision FROM stock_strong_link_notes
                WHERE low_code=? AND high_code=? AND deleted_at IS NULL ORDER BY id DESC""", pair)]
            if versions != data.get("note_versions"):
                raise db.NoteConflictError("关联备注已变化，请重新读取并核对后再移除。")
            conn.execute("DELETE FROM stock_strong_link_notes WHERE low_code=? AND high_code=?", pair)
            conn.execute("DELETE FROM stock_strong_links WHERE low_code=? AND high_code=?", pair)
        elif action == "add_note":
            # Older archives require a value for the retired time field.
            cursor = conn.execute("""INSERT INTO stock_strong_link_notes(low_code,high_code,content,note_date,guide_code,note_time)
                SELECT low_code,high_code,?,?,?,'' FROM stock_strong_links WHERE low_code=? AND high_code=?""",
                                  (*note_fields(data), *pair))
            if not cursor.rowcount:
                raise db.NoteConflictError("强关联已移除，请重新添加后再保存备注。")
        else:
            note_id = data.get("note_id")
            if type(note_id) is not int or not 0 < note_id <= 2**63 - 1:
                raise ValueError("关联备注无效")
            revision = data.get("revision")
            if type(revision) is not int or not 0 <= revision < 2**63 - 1:
                raise db.NoteConflictError("请重新读取关联备注后再操作。")
            target = (*pair, note_id, revision)
            if action == "update_note":
                cursor = conn.execute("""UPDATE stock_strong_link_notes SET content=?,note_date=?,
                    guide_code=COALESCE(?,guide_code),revision=revision+1
                    WHERE low_code=? AND high_code=? AND id=? AND revision=? AND deleted_at IS NULL""",
                                      (*note_fields(data), *target))
            elif action == "delete_note":
                cursor = conn.execute("""UPDATE stock_strong_link_notes SET deleted_at=?,revision=revision+1
                    WHERE low_code=? AND high_code=? AND id=? AND revision=? AND deleted_at IS NULL""", (db.now_iso(), *target))
            else:
                cursor = conn.execute("""UPDATE stock_strong_link_notes SET deleted_at=NULL,revision=revision+1
                    WHERE low_code=? AND high_code=? AND id=? AND revision=? AND deleted_at IS NOT NULL""", target)
            if not cursor.rowcount:
                raise db.NoteConflictError("这条关联备注已被修改或删除，请重新读取后编辑。")
        result = _view(conn, code)
        if action == "delete_note":
            result["undo_revision"] = revision + 1
        return result

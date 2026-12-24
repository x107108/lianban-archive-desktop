"""Track the database changes that can affect the 777 archive."""

ARCHIVE_FIELDS = {
    "days": "date status",
    "events": "date code name market industry boards close pct_change first_time open_times",
    "suspension_records": "date code full_day",
    "verified_suspension_days": "date code",
    "convertible_bonds": "stock_code listed delisted expires",
    "stock_industries": "code industry source fetched_at effective_from",
    "company_registrations": "code province source fetched_at",
    "stock_region_overrides": "code province extra_provinces_json",
    "stock_default_tags": "code tags_json source fetched_at",
    "stock_tag_overrides": "code tags_json revision",
    "stock_tag_exclusions": "code tags_json",
    "tag_aliases": "tag_key name",
    "deleted_tags": "tag_key",
    "stock_notes": "code content",
    "stock_note_entries": "id code",
    "stock_note_options": "entry_id deleted_at",
    "settings": "key value",
}

MINUTE_FIELDS = {
    "sessions": "date code previous_close points_json status source",
    "seven_minutes": "date code previous_close points_json interval",
    "seven_openings": "date code open_price previous_close close source",
    "seven_halts": "date code",
    "broken_pools": "date stocks_json source fetched_at",
}


def install(conn, *, minute=False):
    target = "seven_minute_revisions" if minute else "seven_archive_revision"
    fields = MINUTE_FIELDS if minute else ARCHIVE_FIELDS
    region_trigger = f"{target}_stock_region_overrides_update"
    installed = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (target,)).fetchone()
    if installed:
        if minute:
            return
        old_trigger = conn.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name=?",
                                   (region_trigger,)).fetchone()
        if old_trigger and "extra_provinces_json" in old_trigger[0]:
            return
        fields = {"stock_region_overrides": ARCHIVE_FIELDS["stock_region_overrides"]}

    statements = [
        "BEGIN IMMEDIATE",
        f"CREATE TABLE IF NOT EXISTS {target} (day TEXT PRIMARY KEY, token TEXT NOT NULL)",
        f"INSERT OR IGNORE INTO {target} VALUES ('',hex(randomblob(16)))",
    ]
    if installed:
        statements.append(f"DROP TRIGGER IF EXISTS {region_trigger}")
    for table, columns in fields.items():
        for operation, rows in (("INSERT", ("NEW",)), ("UPDATE", ("OLD", "NEW")), ("DELETE", ("OLD",))):
            conditions = []
            if operation == "UPDATE":
                conditions.append("(" + " OR ".join(f"OLD.{name} IS NOT NEW.{name}" for name in columns.split()) + ")")
            if table == "settings":
                settings = "('range_start','calendar_dates','default_tag_mode')"
                conditions.append("(" + " OR ".join(f"{row}.key IN {settings}" for row in rows) + ")")
            condition = " WHEN " + " AND ".join(conditions) if conditions else ""
            if minute:
                dates = ", ".join(f"({row}.date,hex(randomblob(16)))" for row in rows)
                write = (f"INSERT INTO {target} VALUES {dates} ON CONFLICT(day) DO UPDATE SET token=excluded.token;")
            else:
                write = f"UPDATE {target} SET token=hex(randomblob(16)) WHERE day='';"
            statements.append(f"CREATE TRIGGER IF NOT EXISTS {target}_{table}_{operation.lower()} "
                              f"AFTER {operation} ON {table}{condition} BEGIN {write} END")
    statements.append("COMMIT")
    conn.executescript(";\n".join(statements) + ";")

"""Personal display preferences kept beside the currently selected local archive."""
from contextlib import closing
import json
import re
import sqlite3


FILTERS = {
    "exclude_st", "exclude_gem", "exclude_star", "exclude_bse", "relation_exclude_st", "relation_exclude_gem", "relation_exclude_bse",
    "relation_exclude_latest", "seven_st", "seven_gem", "seven_bse", "timeline_gem", "compare_bse",
    "abnormal_st", "abnormal_gem", "abnormal_bse", "abnormal_star", "abnormal_fund",
}
HISTORIES = {"recent_stocks", "recent_trend_targets"}
PREVIEW_TABS = {
    "stock_preview_tab": ("clues", "history", "basic", "holders"),
    "stock_preview_clue_tab": ("code", "pinyin", "region", "strong-links"),
    "stock_preview_holder_tab": ("common", "float", "holders", "subsidiaries"),
}


def validate(values):
    if not isinstance(values, dict):
        raise ValueError("个人偏好必须按名称提交。")
    for key, value in values.items():
        if key in FILTERS:
            valid = isinstance(value, bool)
        elif key in PREVIEW_TABS:
            valid = value in PREVIEW_TABS[key]
        elif key == "search_default_sort":
            valid = value in ("time", "subgroup")
        elif key == "deferred_industry_columns":
            valid = isinstance(value, dict) and all(
                re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}/(up|broken|down)", scope)
                and isinstance(labels, list) and all(isinstance(label, str) and label.strip() for label in labels)
                for scope, labels in value.items())
        elif key == "relation_height":
            valid = type(value) is int and 600 <= value <= 1600
        elif key in HISTORIES:
            valid = isinstance(value, list) and len(value) <= 10 and all(
                isinstance(stock, dict) and stock.keys() == {"code", "name"}
                and isinstance(stock["code"], str) and re.fullmatch(r"[0-9]{6}", stock["code"])
                and isinstance(stock["name"], str) and 0 < len(stock["name"].strip()) <= 80
                for stock in value)
        elif key == "shareholder_blocked_types":
            valid = isinstance(value, list) and all(
                isinstance(pair, list) and len(pair) == 2 and isinstance(pair[0], str)
                and pair[0].strip() and isinstance(pair[1], bool) for pair in value)
        else:
            raise ValueError("该个人偏好名称不受支持。")
        if not valid:
            raise ValueError(f"个人偏好 {key} 的值无效。")


def preferences(archive, values=None, *, migrate=False):
    path = archive.with_name("personal-preferences.sqlite3")
    if values is not None:
        validate(values)
    if values is None and not path.exists():
        return {}
    with closing(sqlite3.connect(path, timeout=10)) as conn, conn:
        conn.execute("CREATE TABLE IF NOT EXISTS preferences (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        if values:
            conn.execute("BEGIN IMMEDIATE")
            conflict = "DO NOTHING" if migrate else "DO UPDATE SET value=excluded.value"
            for key, value in values.items():
                if key in HISTORIES and value and not migrate:
                    stored = conn.execute("SELECT value FROM preferences WHERE key=?", (key,)).fetchone()
                    if stored:
                        # Two stock tabs can be opened from the same history snapshot.
                        recent = {}
                        for stock in [value[0], *json.loads(stored[0]), *value[1:]]:
                            recent.setdefault(stock["code"], stock)
                        value = list(recent.values())[:10]
                conn.execute(f"INSERT INTO preferences (key, value) VALUES (?, ?) ON CONFLICT(key) {conflict}",
                             (key, json.dumps(value, ensure_ascii=False)))
        return {key: json.loads(value) for key, value in conn.execute("SELECT key, value FROM preferences")}

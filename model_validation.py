"""Read-only evaluation of the four daily leader lists."""
from collections import defaultdict
from contextlib import closing
import json
import sqlite3

import database as db
import first_seal
import intraday
import intraday_timeline as timeline
import leader_auctions


PRESETS = {
    "afternoon-first": "午盘涨停前三 · 首板",
    "morning-first": "早盘换手板前三 · 首板",
    "afternoon-multi": "午盘涨停前三 · 连板",
    "morning-multi": "早盘换手板前三 · 连板",
}


def _local_evidence(archive_path, pools):
    """One read-only connection for all sessions. Never schedule collection."""
    prices = {}
    if not pools:
        return prices
    path = intraday.store_path(archive_path)
    if not path.is_file():
        return prices
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        start, end = min(pools), max(pools)
        if "seal_times" in tables:
            for day, encoded, source in conn.execute(
                    "SELECT date,stocks_json,source FROM seal_times WHERE date BETWEEN ? AND ?", (start, end)):
                if day in pools:
                    timeline.apply_seal_times(pools[day].values(), {"stocks": json.loads(encoded), "source": source})
        if "auctions" in tables:
            prices = leader_auctions.matched_prices_between(conn, start, end)
        reviews = first_seal.reviews(archive_path)
        checks = {(day, code): {} for day in reviews if day in pools for code in reviews[day]}
        if "first_seal_checks" in tables:
            for day, code, data in conn.execute(
                    "SELECT date,code,evidence FROM first_seal_checks WHERE date BETWEEN ? AND ?", (start, end)):
                checks[day, code] = json.loads(data)
        now = db.now_iso()
        for (day, code), evidence in checks.items():
            if code in pools.get(day, {}):
                first_seal.check(pools[day][code], evidence, prices.get(day, {}).get(code),
                                 reviews.get(day, {}).get(code, {}), now[11:19] if day == now[:10] else "23:59:59")
    return prices


def _ranked_samples(conn, archive_path, key, sessions, confirmed):
    period, tier = key.split("-")
    # Preserve T+1 heights even for stocks renamed ST, reset to a different
    # tier, or otherwise excluded from the next session's own ranking.
    heights, pools = defaultdict(dict), defaultdict(dict)
    cursor = conn.cursor()
    cursor.row_factory = None
    for day, code, name, boards, first, last, close, open_times in cursor.execute(
            "SELECT date,code,name,boards,first_time,last_time,close,open_times FROM events WHERE date BETWEEN ? AND ?",
            (sessions[0], sessions[-1])):
        if day not in confirmed:
            continue
        heights[day][code] = boards
        if (boards == 1) == (tier == "first") and not db.is_st_name(name) and db.market_for(code) in ("沪市主板", "深市主板"):
            pools[day][code] = dict(code=code, name=name, boards=boards, first_time=first, last_time=last,
                                    close=close, open_times=open_times)
    halted = defaultdict(set)
    for day, code in conn.execute(
            "SELECT date,code FROM suspension_records WHERE full_day=1 AND date BETWEEN ? AND ? "
            "UNION ALL SELECT date,code FROM verified_suspension_days WHERE date BETWEEN ? AND ?",
            (sessions[0], sessions[-1]) * 2):
        halted[code].add(day)
    prices = _local_evidence(archive_path, pools)
    samples = []
    skipped = 0
    for i in reversed(range(len(sessions))):
        day = sessions[i]
        if day not in confirmed:
            continue
        eligible = pools.get(day, {}).values()
        ranking = timeline.rank_session_leaders(eligible, prices.get(day, {}))[period]
        # One unknown candidate may change the entire top three.
        if ranking["missing"]:
            skipped += 1
            continue
        selected = ranking["rows"]
        if not selected:
            continue
        check = sessions[i + 1] if i + 1 < len(sessions) else ""
        following = heights.get(check, {})

        def outcome(row):
            code = row["code"]
            if not check:
                return "pending", "等待下一交易日"
            if check not in confirmed:
                return "missing", "次日涨停池缺档"
            if check in halted.get(code, ()):
                return "suspended", "次日全天停牌"
            if code not in following:
                return "miss", "次日未入涨停池"
            height = following[code]
            if height != row["boards"] + 1:
                return "missing", f"次日记录为 {height} 板，板数不连续"
            return "hit", f"次日 {height} 板"

        # Count all other eligible stocks at the same height on this date once.
        selected_codes = {row["code"] for row in selected}
        peers = defaultdict(list)
        for row in eligible:
            if row["code"] not in selected_codes:
                result, _ = outcome(row)
                if result in ("hit", "miss"):
                    peers[row["boards"]].append({"code": row["code"], "name": row["name"], "hit": result == "hit"})
        for rank, row in enumerate(selected, 1):
            result, detail = outcome(row)
            others = peers[row["boards"]]
            samples.append({"date": day, "code": row["code"], "name": row["name"], "rank": rank,
                            "evidence": f"第 {rank} 名 · {row['first_time']} · {row['boards']} 板",
                            "check_date": check, "result": result, "detail": detail,
                            "peer_hits": sum(peer["hit"] for peer in others), "peer_count": len(others), "peers": others})
    return samples, skipped


def view(conn, archive_path, key, period):
    if period not in ("20", "60", "120", "250", "all"):
        raise ValueError("请选择有效的验证区间")
    if key not in PRESETS:
        raise ValueError("请选择有效的验证榜单")
    settings = db.get_settings(conn)
    start, end = settings["range_start"], min(settings["range_end"], db.now_iso()[:10])
    coverage = dict(conn.execute("SELECT date,status FROM days WHERE date BETWEEN ? AND ?", (start, end)))
    # Include failed and skipped trading days. A later valid pool must never become T+1.
    sessions = sorted(set(coverage) | {d for d in settings.get("calendar_dates", []) if start <= d <= end})
    if period != "all":
        sessions = sessions[-int(period):]
    confirmed = {d for d in sessions if coverage.get(d) == "ok"}
    response = {"key": key, "presets": PRESETS, "period": period,
                "start": sessions[0] if sessions else "", "end": sessions[-1] if sessions else "",
                "days": len(sessions), "confirmed": len(confirmed), "skipped": 0, "samples": []}
    if confirmed:
        response["samples"], response["skipped"] = _ranked_samples(conn, archive_path, key, sessions, confirmed)
    return response

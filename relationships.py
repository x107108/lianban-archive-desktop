"""Point-in-time stock relationships derived from archived pool observations.

A missing pool member is not proof of a failed limit-up. Win/loss candidates
therefore retain their evidence and are always marked pending verification.
"""
from __future__ import annotations

from collections import defaultdict


def confirmed_suspensions(conn, codes, end):
    marks = ",".join("?" for _ in codes)
    rows = conn.execute(
        f"SELECT date,code FROM suspension_records WHERE full_day=1 AND date<=? AND code IN ({marks}) "
        f"UNION ALL SELECT date,code FROM verified_suspension_days WHERE date<=? AND code IN ({marks})",
        [end, *codes, end, *codes])
    result = defaultdict(set)
    for day, code in rows:
        result[code].add(day)
    return result


def observed_runs(rows, calendar, coverage, suspensions, *, details=True):
    """Shared cycle rules for stock summaries, pair timelines and period leaders."""
    calendar = sorted(set(calendar) | set(coverage))
    indices = {day: index for index, day in enumerate(calendar)}
    runs, previous = [], {}
    for row in rows:
        code, day, boards = row["code"], row["date"], row["boards"]
        left, last_boards, run = previous.get(code, (-1, None, None))
        halted = suspensions.get(code, ())
        right = indices.get(day, -1)
        gap = right - left - 1
        joined = (0 <= left < right and gap <= len(halted)
                  and (boards == last_boards + 1 or gap and boards == 1)
                  and (not gap or all(d in halted for d in calendar[left + 1:right])))
        if joined:
            run["boards"] += 1
            if details and gap:
                run["suspension_dates"].extend(calendar[left + 1:right])
        else:
            run = {"code": code, "boards": boards, "start_known": boards == 1}
            if details:
                run.update(dates=[], suspension_dates=[])
            else:
                run["start"] = day
            runs.append(run)
        if details:
            run["name"] = row["name"]
            run["dates"].append({"date": day, "boards": run["boards"]})
        else:
            run["end"] = day
        previous[code] = right, boards, run
    return runs


def _add_period_leaders(conn, segments, code, peer_code, end, calendar, coverage, exclude_st=False, exclude_gem=False, exclude_bse=False):
    """Pick another stock by the full observed run that intersects each period."""
    from database import is_st_name, market_for

    pools = {}

    def pool(day):
        if day not in pools:
            pools[day] = {row["code"]: row for row in conn.execute(
                "SELECT date,code,name,boards FROM events WHERE date=? AND code NOT IN (?,?)",
                (day, code, peer_code))} if coverage.get(day) == "ok" else {}
        return pools[day]

    indices = {day: index for index, day in enumerate(calendar)}
    eligible = defaultdict(list)
    boundaries = []
    for index, segment in enumerate(segments):
        segment["leader"] = None
        first, last = indices[segment["start"]], indices[segment["end"]]
        candidates = {symbol for day in calendar[first:last + 1] for symbol, row in pool(day).items()
                      if not (exclude_st and is_st_name(row["name"])
                              or exclude_gem and market_for(symbol) == "创业板"
                              or exclude_bse and market_for(symbol) == "北交所")}
        for symbol in candidates:
            eligible[symbol].append(index)
        boundaries.extend(((first - 1, -1, candidates), (last + 1, 1, candidates)))
    if not eligible:
        return

    # A run can only cross an adjacent day with an event or a confirmed halt.
    # Expand both ends until no candidate can continue, then apply the full
    # counter/reset rules to these pools instead of scanning years per stock.
    halted = confirmed_suspensions(conn, eligible, end)
    for position, step, active in boundaries:
        while active and 0 <= position < len(calendar):
            day = calendar[position]
            members = pool(day)
            active = {symbol for symbol in active if symbol in members or day in halted.get(symbol, ())}
            position += step
    ranks = {}

    def consider(run):
        if exclude_st and is_st_name(run["name"]):
            return
        dates = run["dates"]
        height = dates[-1]["boards"]
        for index in eligible[run["code"]]:
            segment = segments[index]
            overlap = next((row["date"] for row in reversed(dates)
                            if segment["start"] <= row["date"] <= segment["end"]), None)
            if overlap is None:
                continue
            rank = (height, overlap)
            previous = segment["leader"]
            if previous is None or rank > ranks[index] or rank == ranks[index] and run["code"] < previous["code"]:
                ranks[index] = rank
                segment["leader"] = {"code": run["code"], "name": run["name"], "max_boards": height,
                                     "start": dates[0]["date"], "end": dates[-1]["date"], "dates": dates}

    rows = (row for day in sorted(pools) for symbol, row in pools[day].items() if symbol in eligible)
    for run in observed_runs(rows, calendar, coverage, halted):
        consider(run)


def stock_pair_comparison(conn, code, peer_code, start, end, settings, exclude_st=False, exclude_gem=False, exclude_bse=False):
    """Full observed runs for two stocks, grouped by shared limit-up days.

    Confirmed full suspensions preserve runs, including source counter resets.
    Missing dates and unseen first boards are never filled.
    """
    coverage = {row["date"]: row["status"] for row in conn.execute(
        "SELECT date,status FROM days WHERE date<=?", (end,))}
    calendar = sorted(day for day in set(settings.get("calendar_dates", [])) | set(coverage) if day <= end)
    rows = [dict(row) for row in conn.execute(
        "SELECT e.date,e.code,e.name,e.boards FROM events e "
        "JOIN days d ON d.date=e.date AND d.status='ok' "
        "WHERE e.code IN (?,?) AND e.date<=? ORDER BY e.date,e.code", (code, peer_code, end))]
    runs = observed_runs(rows, calendar, coverage, confirmed_suspensions(conn, [code, peer_code], end))

    parent = list(range(len(runs)))
    def root(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    day_runs = defaultdict(dict)
    for index, run in enumerate(runs):
        for observation in run["dates"]:
            if start <= observation["date"] <= end:
                day_runs[observation["date"]][run["code"]] = index
    shared = {}
    for day, members in day_runs.items():
        if code in members and peer_code in members:
            parent[root(members[peer_code])] = root(members[code])
            shared[day] = members[code]

    groups = defaultdict(lambda: {"target_dates": [], "peer_dates": [], "common_dates": []})
    related_roots = {root(index) for index in shared.values()}
    for index, run in enumerate(runs):
        group_id = root(index)
        if group_id in related_roots:
            key = "target_dates" if run["code"] == code else "peer_dates"
            groups[group_id][key].extend(run["dates"])
    for day, index in shared.items():
        groups[root(index)]["common_dates"].append(day)
    segments = []
    for segment in groups.values():
        for key in ("target_dates", "peer_dates", "common_dates"):
            segment[key].sort(key=(lambda row: row["date"]) if key != "common_dates" else None)
        days = [row["date"] for key in ("target_dates", "peer_dates") for row in segment[key]]
        segments.append({**segment, "start": min(days), "end": max(days)})
    segments.sort(key=lambda segment: (segment["end"], segment["start"]), reverse=True)
    _add_period_leaders(conn, segments, code, peer_code, end, calendar, coverage, exclude_st, exclude_gem, exclude_bse)
    return {"code": code, "peer_code": peer_code, "range_start": start, "range_end": end,
            "segments": segments}


def stock_relationships(conn, code, start, end, settings, *, cycles=()):
    """Compare same-height peers and attach the next market day's pool to each cycle."""
    # Both endpoints must be within the requested period. Later observations,
    # including today's stock names, must never affect historical results.
    target_days = [row["date"] for row in conn.execute(
        "SELECT e.date FROM events e "
        "JOIN days d ON d.date=e.date AND d.status='ok' "
        "WHERE e.code=? AND e.date BETWEEN ? AND ? ORDER BY e.date", (code, start, end))]

    coverage = {row["date"]: row["status"] for row in conn.execute(
        "SELECT date,status FROM days WHERE date<=?", (end,))}
    calendar = sorted(set(settings.get("calendar_dates", [])) | set(coverage))
    next_dates = {day: calendar[i + 1] for i, day in enumerate(calendar[:-1])}
    needed = set(target_days)
    needed.update(next_dates[day] for day in tuple(needed) if coverage.get(next_dates.get(day)) == "ok")
    by_date = {day: {} for day in needed}
    marks = ",".join("?" for _ in needed)
    for day, symbol, name, market, boards in conn.execute(
            f"SELECT date,code,name,market,boards FROM events WHERE date IN ({marks}) ORDER BY date,code", tuple(needed)):
        by_date[day][symbol] = {"code": symbol, "name": name, "market": market, "boards": boards}
    # Only a confirmed suspension can make the observed height differ from
    # the source counter. The run may begin before the requested window.
    codes = {member for pool in by_date.values() for member in pool}
    halted = confirmed_suspensions(conn, codes, end)
    # A counter reset can only affect today's height when a halt falls within
    # the preceding N sessions for a reported N-board stock.
    indices = {day: index for index, day in enumerate(calendar)}
    affected = {symbol for day, pool in by_date.items() for symbol, member in pool.items()
                if symbol in halted and not halted[symbol].isdisjoint(
                    calendar[max(0, indices[day] - member["boards"]):indices[day]])}
    if affected:
        history = conn.execute(
            "SELECT e.date,e.code,e.name,e.boards FROM events e JOIN days d ON d.date=e.date AND d.status='ok' "
            "WHERE e.date<=? AND e.code IN (" + ",".join("?" for _ in affected) + ") ORDER BY e.code,e.date",
            [end, *affected])
        for run in observed_runs(history, calendar, coverage, halted):
            if run["suspension_dates"]:
                for observation in run["dates"]:
                    if observation["date"] in needed:
                        by_date[observation["date"]][run["code"]]["boards"] = observation["boards"]
    cycle_by_end = {cycle["end"]: cycle for cycle in cycles}
    opponents, cooccurrences, rounds = {}, {}, []

    for day in target_days:
        target = by_date[day][code]
        height = target["boards"]
        for peer in by_date[day].values():
            if peer["code"] == code:
                continue
            common = cooccurrences.setdefault(peer["code"], {
                "code": peer["code"], "name": peer["name"], "market": peer["market"], "dates": []})
            common["name"] = peer["name"]  # Latest shared-day name, never a future name.
            common["dates"].append({"date": day, "target_boards": height, "peer_boards": peer["boards"],
                                    "peer_name": peer["name"]})

        peers = [peer for peer in by_date[day].values() if peer["code"] != code
                 and peer["boards"] == height]
        next_day = next_dates.get(day)
        within_range = bool(next_day and next_day <= end)
        ready = within_range and coverage.get(next_day) == "ok"
        next_rows = by_date.get(next_day, {}) if ready else {}
        target_next = next_rows.get(code)
        target_advanced = bool(target_next and target_next["boards"] == height + 1)
        round_record = {"date": day, "next_date": next_day if within_range else None,
                        "next_trading_date": next_day,
                        "boards": height, "peer_count": len(peers), "wins": [], "losses": [],
                        "together_count": 0, "unresolved_count": 0,
                        "status": "compared" if ready else "missing" if within_range else "cutoff",
                        "target_next_boards": target_next["boards"] if target_next else None}
        if day in cycle_by_end:
            cycle_by_end[day]["following_day"] = {
                "date": next_day, "status": "ok" if ready else round_record["status"],
                "rows": [{"code": row["code"], "name": row["name"], "boards": row["boards"],
                          "is_target": row["code"] == code} for row in next_rows.values()]}
        round_record["cohort"] = []
        for member in [target, *peers]:
            following = next_rows.get(member["code"])
            promotion = ("pending" if not ready else "suspended" if next_day in halted.get(member["code"], ())
                         else "advanced" if following and following["boards"] == height + 1
                         else "other_height" if following else "not_in_pool")
            round_record["cohort"].append({"code": member["code"], "name": member["name"], "boards": height,
                                          "next_boards": following["boards"] if following else None,
                                          "promotion_status": promotion, "is_target": member["code"] == code})
        for peer in peers:
            peer_next = next_rows.get(peer["code"])
            peer_advanced = bool(peer_next and peer_next["boards"] == height + 1)
            outcome = None
            # A contradictory board reset is not a defeat. Only an observed
            # promotion vs. absence creates a candidate.
            if next_day in halted.get(code, ()) or next_day in halted.get(peer["code"], ()):
                round_record["unresolved_count"] += 1
            elif ready and target_advanced and peer_next is None:
                outcome = "wins"
            elif ready and peer_advanced and target_next is None:
                outcome = "losses"
            elif ready and target_advanced and peer_advanced:
                round_record["together_count"] += 1
            else:
                round_record["unresolved_count"] += 1
            if outcome:
                round_record[outcome].append({"code": peer["code"], "name": peer["name"]})
                rival = opponents.setdefault(peer["code"], {
                    "code": peer["code"], "name": peer["name"], "market": peer["market"],
                    "wins": [], "losses": []})
                rival["name"] = peer["name"]
                rival[outcome].append({"date": day, "next_date": next_day, "boards": height,
                                       "verification": "pending", "evidence": "promotion_vs_not_in_pool"})
        if not peers:
            round_record["outcome"] = "no_peers"
        elif not ready:
            round_record["outcome"] = round_record["status"]
        elif round_record["wins"]:
            round_record["outcome"] = "win"
        elif round_record["losses"]:
            round_record["outcome"] = "loss"
        elif target_advanced and round_record["together_count"]:
            round_record["outcome"] = "together"
        else:
            round_record["outcome"] = "unresolved"
        rounds.append(round_record)

    common_rows = []
    for row in cooccurrences.values():
        # Keep a full date-by-date name history for renamed stocks, otherwise share the row name.
        if all(day["peer_name"] == row["name"] for day in row["dates"]):
            for day in row["dates"]:
                day.pop("peer_name")
        row["dates"].reverse()
        row.update(count=len(row["dates"]), last_date=row["dates"][0]["date"])
        common_rows.append(row)
    # Stable ties: latest common date first, then stock code.
    common_rows.sort(key=lambda row: row["code"])
    common_rows.sort(key=lambda row: (row["count"], row["last_date"]), reverse=True)

    results = {}
    for outcome in ("wins", "losses"):
        result = []
        for rival in opponents.values():
            evidence = list(reversed(rival[outcome]))
            if evidence:
                result.append({"code": rival["code"], "name": rival["name"], "market": rival["market"],
                               "count": len(evidence), "last_date": evidence[0]["next_date"], "rounds": evidence,
                               "verification": "pending"})
        result.sort(key=lambda row: row["code"])
        result.sort(key=lambda row: (row["count"], row["last_date"]), reverse=True)
        results[outcome] = result

    comparable = [row for row in rounds if row["peer_count"] and row["status"] == "compared"]
    pending = [row for row in rounds if row["peer_count"] and row["status"] != "compared"]
    cutoff = next((row for row in reversed(pending) if row["status"] == "cutoff"), None)
    next_result_date = cutoff["next_trading_date"] if cutoff else None
    empty_reasons = {}
    for outcome, title in (("wins", "赢过"), ("losses", "输给")):
        if results[outcome]:
            empty_reasons[outcome] = ""
        elif not target_days:
            empty_reasons[outcome] = "已收录数据中没有本票的涨停记录，无法比较胜负。"
        elif not any(row["peer_count"] for row in rounds):
            empty_reasons[outcome] = "本票涨停日中未发现同日同板数的对手，暂无竞争记录。"
        elif cutoff:
            next_label = f"{next_result_date} 的结果" if next_result_date else "下一交易日的结果"
            empty_reasons[outcome] = (f"本票最后在 {cutoff['date']} 收录为 {cutoff['boards']} 板；"
                                     f"{cutoff['boards']} 进 {cutoff['boards'] + 1} 需要查看{next_label}，"
                                     f"超出当前数据收录范围。已收录数据中尚无{title}对手的记录。")
        elif pending:
            empty_reasons[outcome] = f"有 {len(pending)} 轮下一交易日数据未确认；已比较轮次中暂无{title}对手的记录。"
        elif outcome == "losses" and comparable and all(
                row["target_next_boards"] == row["boards"] + 1 for row in comparable):
            empty_reasons[outcome] = f"已收录数据可比较的 {len(comparable)} 轮中，本票均晋级，暂无输给对手的记录。"
        else:
            empty_reasons[outcome] = f"已比较轮次中没有符合单方晋级条件的{title}记录；共同晋级或共同未入池不计胜负。"

    return {"range_start": start, "range_end": end, "target_limit_days": len(target_days),
            "competition": {**results, "rounds": list(reversed(rounds)),
                            "win_count": sum(row["count"] for row in results["wins"]),
                            "loss_count": sum(row["count"] for row in results["losses"]),
                            "win_round_count": sum(row["outcome"] == "win" for row in rounds),
                            "loss_round_count": sum(row["outcome"] == "loss" for row in rounds),
                            "pending_rounds": len(pending),
                            "compared_rounds": len(comparable),
                            "empty_reasons": empty_reasons, "next_result_date": next_result_date,
                            "verification": "pending",
                            "scope_note": "每个周期从首板到末板后的首个交易日，按日展示全市场已收录的涨停梯队，包含 ST。"
                                          "胜负只比较同日同板数的股票，次日单方晋级按批次记 1 轮。"
                                          "复牌连板按已确认的周期累计，次日全天停牌的对手组合不计胜负。"
                                          "未入池一方待行情核实，不代表已确认断板。"},
            "cooccurrences": {"rows": common_rows, "stock_count": len(common_rows),
                              "scope_note": "统计本票涨停时，同日被收录的其他股票；全市场、不限板数，每只股票每天计 1 次，不含本票。"}}

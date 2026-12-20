"""Confirmed MA evidence ranges, frozen in the accepted evolution command."""
from collections import defaultdict
from datetime import datetime, timezone

from session_ingestion.queries import SessionQueries
from team_skills.config import evidence_thresholds
from team_skills.evolution.session_processing import evidence_user


def validate_ranges(value):
    if not isinstance(value, list) or len(value) > 200:
        raise ValueError("ma_evidence_ranges must be an array with at most 200 entries")
    rows, seen, names = [], set(), set()
    for rule in value:
        required = {"connection_id", "skill_id", "skill_name"}
        if (not isinstance(rule, dict) or not required <= rule.keys()
                or rule.keys() - (required | {"min_version", "since"})
                or any(not isinstance(rule[k], str) or not rule[k].strip() or len(rule[k]) > 200 for k in required)):
            raise ValueError("each range requires connection_id, skill_id and skill_name")
        key = (rule["connection_id"], rule["skill_id"])
        name_key = rule["connection_id"], rule["skill_name"]
        if key in seen or name_key in names:
            raise ValueError("duplicate MA evidence range")
        seen.add(key)
        names.add(name_key)
        floor, since = rule.get("min_version"), rule.get("since")
        if floor is None and since is None:
            raise ValueError("specify min_version, since, or both")
        if floor is not None and (type(floor) is not int or floor < 1):
            raise ValueError("min_version must be a positive integer")
        row = dict(rule)
        if since is not None:
            try:
                stamp = datetime.fromisoformat(since)
                if stamp.utcoffset() is None:
                    raise ValueError
                row["since"] = stamp.astimezone(timezone.utc).isoformat()
            except (TypeError, ValueError, OverflowError):
                raise ValueError("since requires an ISO timestamp with timezone") from None
        rows.append(row)
    return rows


def matches(row, rule):
    meta = row["meta"]
    if row["decision"] != "valuable" or meta.get("ma_connection_id") != rule["connection_id"]:
        return False
    if since := rule.get("since"):
        stamp = row["business_time"]
        if isinstance(stamp, str):
            stamp = datetime.fromisoformat(stamp)
        if stamp is None or stamp < datetime.fromisoformat(since):
            return False
    floor = rule.get("min_version")
    for ref in meta.get("used_skill_versions") or ():
        if ref.get("skill_id") != rule["skill_id"]:
            continue
        version = str(ref.get("version") or "")
        if floor is None or (version.isascii() and version.isdigit() and int(version) >= floor):
            return True
    return False


async def range_inputs(conn, repo, tx, payload, *, scheduling=False, preview=False):
    """Filter before the batch limit. Never admit a different Skill from a recovered Session."""
    rules = payload["config"].get("ma_evidence_ranges") or []
    by_connection = {}
    for rule in rules:
        by_connection.setdefault(rule["connection_id"], []).append(rule)
    configured_names = {r["skill_name"] for r in rules}
    connection_scope = payload.get("connection_id")
    limit = min(200, max(1, int(payload["config"]["evolution_max_sessions"])))
    accepted = datetime.fromisoformat(payload["accepted_at"])
    ids = payload.get("session_ids") or None
    explicit = bool(ids and payload.get("reprocess"))
    selected, cursor, chosen = [], None, {}
    eligible = batch = 0
    groups = defaultdict(list)
    while preview or len(selected) < limit:
        page = await SessionQueries(tx).evolution_page(
            conn, session_ids=ids, after=cursor, limit=200, include_skipped=True,
            with_scope_meta=bool(rules or scheduling), connection_id=connection_scope or None,
        )
        if not page:
            break
        consumed = await repo.consumed(conn, page)
        recoverable = await repo.range_recoverable(conn, page, rules) if rules and consumed else set()
        processed = await repo.range_receipts(conn, page) if rules and not explicit else set()
        for row in page:
            if row["ingested_at"] > accepted:
                break
            meta = row.get("meta") or {}
            key = row["session_id"], row["content_hash"]
            connection = meta.get("ma_connection_id")
            item = {k: v.isoformat() if isinstance(v, datetime) else v for k, v in row.items()
                    if k not in {"meta", "decision"}}
            if rules:
                item.update(ma_parent_session_id=meta.get("ma_parent_session_id"),
                            user_attribution=meta.get("user_attribution"), ma_connection_id=connection)
            if connection in by_connection:
                configured = by_connection[connection]
                matched = [r for r in configured if matches(row, r)
                           and (not payload.get("target_skill") or payload["target_skill"] == r["skill_name"])
                           and (*key, connection, r["skill_id"]) not in processed
                           and (explicit or key not in consumed or (*key, r["skill_name"]) in recoverable)]
                used = set(row["meta"].get("used_skills") or ())
                used.update(ref["name"] for ref in row["meta"].get("used_skill_versions") or () if ref.get("name"))
                others = used - {r["skill_name"] for r in configured}
                if key in consumed and not explicit:
                    others.clear()
                if not matched and not others and (used or key in consumed or payload.get("target_skill")):
                    continue
                item["ma_evidence_ranges"] = matched
                item["range_facts"] = {"ma_connection_id": connection, "decision": row["decision"],
                                       "used_skill_versions": row["meta"].get("used_skill_versions") or []}
                item["other_skills"] = sorted(others)
            elif not explicit and key in consumed:
                continue
            # Branch keys are logical names. Reserve each relevant name for exactly one source
            # connection per cycle, including legacy sources that share a configured name.
            names = ({r["skill_name"] for r in item["ma_evidence_ranges"]} | set(item["other_skills"])
                     if "ma_evidence_ranges" in item else set(meta.get("used_skills") or ()))
            relevant = names & configured_names
            eligible += 1
            if preview and batch >= limit:
                continue
            if any(chosen.get(name, connection) != connection for name in relevant):
                continue
            chosen.update(dict.fromkeys(relevant, connection))
            if preview:
                batch += 1
                continue
            if connection and relevant:
                item["range_connections"] = dict.fromkeys(sorted(relevant), connection)
            if scheduling:
                # The Worker checks evidence per Skill, after selecting one
                # source for each configured name and applying the batch limit.
                parent = connection, meta.get("ma_parent_session_id")
                identity = parent if all(parent) else (
                    key[0] if key[0].startswith("conversation_") else meta.get("client_source_id") or key[0])
                user = evidence_user(row["user_id"], {"meta": meta})
                for name in names or {None}:
                    groups[(connection, name)].append((identity, user, bool(all(parent))))
            selected.append(item)
            if len(selected) == limit:
                break
        if len(page) < 200 or page[-1]["ingested_at"] > accepted:
            break
        cursor = page[-1]["ingested_at"], page[-1]["session_id"]
    if preview:
        return {"eligible": eligible, "limit": limit, "batch": batch, "remaining": eligible - batch,
                "mode": payload["config"].get("evolution_trigger_mode", "manual")}
    if scheduling:
        min_sessions, min_users = evidence_thresholds(payload["config"])
        return any(
            len({identity for identity, _, _ in group}) >= min_sessions
            and (len({user for _, user, _ in group if user}) >= min_users
                 or len({identity for identity, user, ma in group if ma and not user}) >= max(2, min_sessions))
            for group in groups.values()
        )
    return selected

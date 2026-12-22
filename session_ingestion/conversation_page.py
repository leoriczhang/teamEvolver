"""Page conversations before expanding their immutable archive rows."""


async def conversation_page(conn, schema, where, params, direction, limit, offset):
    # Only a client-issued source fingerprint within one user/runtime can link batches.
    # Match filters against any batch, then return the complete conversation.
    cte = f"""
        WITH classified AS (
          SELECT session_id,user_id,source,decision,judge,meta,content_ref,content_hash,business_time,ingested_at,
                 CASE WHEN source IN ('push','conversation') AND meta->>'client_source_id' ~ '^[a-f0-9]{{64}}$'
                           AND coalesce(meta->>'runtime_type','') NOT IN ('','managed-agents')
                      THEN jsonb_build_array(user_id,meta->>'runtime_type',meta->>'client_source_id')
                      ELSE jsonb_build_array(session_id) END AS gid,
                 ({where.removeprefix('WHERE ')}) AS matched
          FROM {schema}.sessions
        ), groups AS (
          SELECT gid,max(business_time) AS latest FROM classified GROUP BY gid HAVING bool_or(matched)
        )
    """
    rows = await conn.fetch(cte + f"""
        , page AS (
          SELECT *,count(*) OVER() AS total FROM groups ORDER BY latest {direction} NULLS LAST,gid {direction}
          LIMIT $8 OFFSET $9
        )
        SELECT c.*,p.total FROM page p JOIN classified c USING(gid)
        ORDER BY p.latest {direction} NULLS LAST,p.gid {direction},c.business_time NULLS LAST,c.session_id
    """, *params, limit, offset)
    total = rows[0]["total"] if rows else (
        await conn.fetchval(cte + "SELECT count(*) FROM groups", *params) if offset else 0
    )
    return rows, total


def combine(rows, values):
    groups = {}
    for row, value in zip(rows, values):
        groups.setdefault(row["gid"], []).append(value)
    result = []
    for members in groups.values():
        analysis = next((m for m in members if m["source"] == "conversation"), None)
        members = [m for m in members if m["source"] != "conversation"]
        if not members:
            if analysis:
                result.append(analysis)
            continue
        first = members[0]
        if len(members) == 1 and not analysis and not first["meta"].get("analysis_owner"):
            result.append(first)
            continue
        counts = [m["num_turns"] for m in members]
        turns = [m["meta"].get("client_turn_ids") for m in members]
        verified = all(isinstance(ids, list) and len(ids) == count for ids, count in zip(turns, counts))
        data = {
            **first, "judge": {}, "decision": "", "status": "archived",
            "num_turns": (len({t for ids in turns for t in ids}) if verified else
                          sum(counts) if all(isinstance(n, int) for n in counts) else None),
            "turn_count_basis": "distinct" if verified else "batch_sum",
            "timestamp": max((m["timestamp"] for m in members if m["timestamp"]), default=None),
            "ingested_at": max((m["ingested_at"] for m in members if m["ingested_at"]), default=None),
            "used_skills": list(dict.fromkeys(s for m in members for s in m["used_skills"])),
            "models": list(dict.fromkeys(n for m in members for n in m.get("models", []))),
            "used_skill_versions": [s for m in members for s in m["used_skill_versions"]],
            "batches": [{k: m[k] for k in ("session_id", "title", "timestamp", "ingested_at", "num_turns")}
                        for m in members],
        }
        if analysis and not analysis["meta"].get("analysis_pending"):
            data.update({k: analysis[k] for k in ("session_id", "title", "status", "decision", "judge", "meta",
                                                  "num_turns", "used_skills", "used_skill_versions")})
            data.update(analysis_state="ready", turn_count_basis="conversation", value_judge={
                "decision": analysis["decision"]})
        elif first["meta"].get("analysis_owner"):
            data["analysis_state"] = "pending"
        result.append(data)
    return result

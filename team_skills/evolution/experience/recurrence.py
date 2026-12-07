"""Turn consolidated reference provenance into leads for formal Skill planning."""

from session_ingestion.queries import SessionQueries
from team_replay.fingerprints import ineligibility_reason
from team_skills.evolution.session_processing import independent_session_id, load_sessions
from team_skills.library.publication_policy import experience_path

CONTEXT_KEY = "recurring_experiences"


def recurring_query_context(leads, sessions):
    """Attach opening requests from distinct real tasks, never from repeated slices."""
    from team_skills.evolution.experience.distillation import opening_user_requests

    openings = opening_user_requests(sessions)
    parents = {s["session_id"]: independent_session_id(s) for s in sessions}
    context = {}
    for lead in leads:
        queries = {}
        for ref in lead["sources"]:
            sid = ref["session_id"]
            if openings.get(sid) and parents.get(sid):
                queries.setdefault(parents[sid], {"session_id": sid, "opening_request": openings[sid]})
            if len(queries) >= 4:
                break
        if len(queries) >= 2:
            context[lead["path"]] = list(queries.values())
    return context


async def add_historical_sources(task, services, repo, name, planning, batch, current_execution):
    """Recover older eligible sources outside the normal recent-evidence window."""
    known = {s["session_id"] for s in planning}
    ids = list(dict.fromkeys(ref["session_id"] for entry in batch.get("sources", [])
                            for ref in reversed(entry["sources"]) if ref["session_id"] not in known))[:48]
    if not ids:
        return planning
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        history = await repo.evidence(conn, name, limit=len(ids), session_ids=ids)
    return planning + [s for s in history if not current_execution or not ineligibility_reason(s, current_execution)]


def recurring_experiences(batch, bundle, sessions):
    parents = {s["session_id"]: independent_session_id(s) for s in sessions}
    topics = set(batch.get("topic_paths", []))
    leads = []
    for entry in batch.get("sources", []):
        path = entry["path"]
        # Sources for different steps under one Topic do not corroborate a single method.
        if path in topics or path not in bundle or not experience_path(path):
            continue
        sources = [ref for ref in entry["sources"] if parents.get(ref["session_id"])]
        count = len({parents[ref["session_id"]] for ref in sources})
        if count >= 2:
            leads.append({"path": path, "independent_sessions": count, "sources": sources})
    return sorted(leads, key=lambda lead: (-lead["independent_sessions"], lead["path"]))[:12]


async def read_originals(task, services, planning, leads, payloads):
    """Only fetch eligible historical sources; never substitute a changed archive."""
    referenced = {ref["session_id"] for lead in leads for ref in lead["sources"]}
    historical = {s["session_id"]: s["content_hash"] for s in planning
                  if s["session_id"] in referenced and s.get("_evidence_window") == "historical"}
    if not historical:
        return planning
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        rows = await SessionQueries(services.tx).evolution_page(
            conn, session_ids=list(historical), limit=len(historical), include_skipped=True,
        )
    originals = []
    for row in rows:
        if historical.get(row["session_id"]) != row["content_hash"]:
            continue
        try:
            originals.extend(await load_sessions([row], payloads))
        except (FileNotFoundError, ValueError):
            continue  # A projection without the original trace cannot support promotion.
    by_id = {s["session_id"]: {**s, "_evidence_window": "historical"} for s in originals}
    return [by_id.get(s["session_id"], s) for s in planning]


def cites_recurrence(result, leads, sessions):
    claims = (result.get("evidence_classification") or {}).get("team_skill") or []
    parents = {s["session_id"]: independent_session_id(s) for s in sessions}
    evidence = {lead["path"]: {ref["session_id"] for ref in lead["sources"]} for lead in leads}
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        path, ids = claim.get("experience_path"), claim.get("supporting_session_ids")
        if isinstance(path, str) and isinstance(ids, list) and all(isinstance(sid, str) for sid in ids):
            supported = evidence.get(path, set())
            if set(ids) <= supported and len({parents[sid] for sid in ids if sid in parents}) >= 2:
                return True
    return False

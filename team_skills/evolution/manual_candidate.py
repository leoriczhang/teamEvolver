"""Stage operator edits against the current published Skill."""
from team_skills.candidates.repository import CandidateRepository, CandidateStateError
from team_skills.library.bundle import encode_bundle_payload
from team_skills.library.publication_policy import changed_paths
from team_skills.library.repository import SkillLibraryRepository


async def stage_edit(conn, tx, *, tenant_id, name, head, baseline, bundle, limits, actor, origin="human_authored"):
    version = head["version"]
    paths = changed_paths(baseline, bundle)
    if not paths:
        return {"status": "unchanged", "version": version}
    library = SkillLibraryRepository(tx)
    locked_head = await library.lock_evolution_head(conn, name)
    if not locked_head or locked_head["version"] != version:
        raise CandidateStateError("Published Skill changed; reload before saving")
    repo = CandidateRepository(tx)
    live = await repo.live_for_skill(conn, name)
    if live:
        if await repo.read_bundle(conn, live["candidate_id"]) == bundle and live["base_version"] == version:
            return {"status": "candidate_created", "candidate_id": live["candidate_id"], "version": version}
        raise CandidateStateError("This Skill already has a pending Candidate; review it before staging another")
    detail = {
        "rationale": "Changes staged by a workspace operator",
        "user_modified": True,
        "publication_origin": origin,
        "file_changes": [{"path": path, "operation": "upsert" if path in bundle else "delete",
                          "reason": "Manual Skill edit"} for path in sorted(paths) if path != "SKILL.md"],
    }
    if head.get("backend") == "managed-agents":
        detail["baseline_identity"] = {
            key: head[key] for key in ("backend", "skill_id", "connection_id", "version")
        }
        detail["baseline_bundle"] = encode_bundle_payload(baseline)
    item = await repo.create(
        conn, tenant_id=tenant_id, skill_name=name, bundle=bundle, limits=limits,
        proposed_action="update", base_version=version, detail=detail, actor=actor,
    )
    return {"status": "candidate_created", "candidate_id": item["candidate_id"], "version": version}

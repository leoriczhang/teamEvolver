"""Candidate read models and exact version provenance from PostgreSQL."""
from __future__ import annotations

import asyncio

from team_replay.datasets.repository import DatasetRepository
from team_replay.repository import ReplayRepository
from team_skills.candidates.repository import CandidateRepository
from team_skills.evolution.change_review import candidate_review_groups
from team_skills.evolution.kernel.helpers import parse_skill_content
from team_skills.evolution.publication_records import candidate_publication, content_origin
from team_skills.evolution.source_datasets import validation_connections
from team_skills.library.bundle import decode_bundle_payload, diff_skill_bundles, encode_bundle_payload
from team_skills.library.publication_policy import experience_path
from team_skills.library.repository import SkillLibraryRepository
from team_skills.library.store import snapshot
from teamEvolver.runtime.repository import WorkerTaskRepository


def skill_payload(name: str, bundle: dict, *, include_bundle: bool = True) -> dict | None:
    if not bundle:
        return None
    return {
        **parse_skill_content(name, bundle["SKILL.md"].decode("utf-8")),
        **({"bundle": encode_bundle_payload(bundle)} if include_bundle else {}),
    }


def feedback(item: dict, events: list[dict]) -> dict:
    history = []
    for event in events:
        changes = dict(event["detail"]) if event["kind"] == "feedback" else {}
        if event["to_status"] == "published":
            changes.update(adopted=True, rejected=False)
        elif event["to_status"] == "rejected":
            changes.update(adopted=False, rejected=True)
        for field in ("reviewed", "adopted", "rejected"):
            if field in changes:
                history.append({
                    "field": field, "value": changes[field], "actor_id": event["actor"],
                    "actor_name": event["actor"], "at": event["created_at"].isoformat(),
                    "candidate_revision": event["revision"], "version": event["seq"],
                    **({"rejection": event["detail"]["rejection"]} if field == "rejected"
                       and event["to_status"] == "rejected" and event["detail"].get("rejection") else {}),
                })
    return {
        **{key: item[key] for key in ("reviewed", "adopted", "rejected")},
        "version": events[-1]["seq"] if events else 0,
        "updated_at": item["updated_at"].isoformat(), "history": history,
    }


def compact_evaluation(evaluation: dict | None) -> dict | None:
    """List rows carry verdicts and counts; full evidence stays in detail."""
    if not evaluation:
        return evaluation
    replay = evaluation.get("replay") or {}
    compact = {key: replay[key] for key in (
        "status", "verdict", "accepted", "reason", "error", "runtime_gate", "sampling",
        "efficiency", "no_regression", "total", "completed", "failed", "succeeded", "case_count",
        "validation_method", "validation_scope", "validation_scope_kind", "baseline_mode",
        "candidate_completed", "ab_completed", "ab_verdict", "comparison",
        "basic_validation", "assessment", "issues", "validation_targets",
    ) if key in replay}
    if not compact.get("error"):
        for case in replay.get("cases") or []:
            error = (case.get("candidate") or {}).get("error")
            if replay.get("validation_method") != "candidate_execution":
                error = (case.get("baseline") or {}).get("error") or error
            if error:
                compact["error"] = error
                break
    checklist = {
        side: {key: value for key, value in report.items() if key in (
            "all_satisfied", "case_count", "total", "satisfied_count", "unmet_count", "judge",
        )}
        for side, report in (replay.get("checklist") or {}).items()
    }
    if checklist:
        compact["checklist"] = checklist
    if replay.get("decision_policy"):
        compact["decision_policy"] = {
            key: value for key, value in replay["decision_policy"].items() if key != "checklist"
        }
    return {
        **{key: evaluation[key] for key in (
            "skill_name", "proposed_action", "recommended_publish", "candidate_revision",
            "status", "static_validation",
        ) if key in evaluation},
        "replay": compact, "summary_only": True,
        **({"recommended_publish": False} if replay.get("validation_method") == "experience_review" else {}),
    }


def checklist_evidence(report: dict) -> dict:
    """Keep checklist judgements without embedded traces or media artifacts."""
    result = {key: value for key, value in report.items() if key in (
        "all_satisfied", "case_count", "total", "satisfied_count", "unmet_count", "judge", "rounds",
    )}
    if "items" in report:
        result["items"] = [
            {key: value for key, value in item.items() if key in ("id", "text", "kind", "satisfied", "evidence")}
            for item in report["items"]
        ]
    if "reports" in report:
        result["reports"] = [checklist_evidence(item) for item in report["reports"]]
    return result


def detail_evaluation(evaluation: dict | None) -> dict | None:
    """Load review evidence first; replay transcripts are explicitly requested."""
    result = compact_evaluation(evaluation)
    if not result:
        return result
    result.pop("summary_only", None)
    result.update(cached=True, replay_details_omitted=True)
    replay = evaluation.get("replay") or {}
    if replay.get("checklist"):
        result["replay"]["checklist"] = {
            side: checklist_evidence(report) for side, report in replay["checklist"].items()
        }
    result["replay"]["case_count"] = len(replay.get("cases") or [])
    return result


def evolution_feedback(evaluation: dict | None) -> dict:
    """Give planners verdict evidence without reprocessing old Replay bodies."""
    result = detail_evaluation(evaluation) or {}
    if not result:
        return result
    cases = []
    for case in (evaluation.get("replay") or {}).get("cases") or []:
        item = {key: case[key] for key in (
            "case_id", "dataset_id", "dataset_name", "selection", "evidence_window", "query",
        ) if key in case}
        for side in ("baseline", "candidate"):
            branch = case.get(side) or {}
            item[side] = {key: branch[key] for key in (
                "status", "ok", "completed", "error", "error_code", "session_id", "trace_ids",
                "interaction_turns", "tool_call_count", "input_tokens", "output_tokens",
                "total_tokens", "elapsed_seconds", "metrics_incomplete_reasons",
            ) if key in branch}
            if branch.get("checklist_report"):
                item[side]["checklist_report"] = checklist_evidence(branch["checklist_report"])
        cases.append(item)
    result["replay"]["cases"] = cases
    return result


async def candidate_baseline_bundle(conn, tx, item):
    if not item["base_version"]:
        return {}
    saved = item["detail"].get("baseline_bundle")
    if saved:
        return decode_bundle_payload(saved)
    return await SkillLibraryRepository(tx).read_version_bundle(
        conn, item["skill_name"], item["base_version"], local=True,
    )


async def candidate_payload(conn, tx, item: dict, *, compact: bool = False, include_replay: bool = True,
                            disabled_replay=None) -> dict:
    repo = CandidateRepository(tx)
    events = await repo.events(conn, item["candidate_id"])
    detail = item["detail"]
    payload = {
        **detail, "job_id": item["candidate_id"], "skill_name": item["skill_name"],
        "base_version": item["base_version"],
        "baseline": {
            **(detail.get("baseline_identity") or {}),
            "skill_name": item["skill_name"], "version": item["base_version"],
            "kind": "version" if item["base_version"] > 0 else
            "new" if item["proposed_action"] in {"create", "create_skill"} else "unknown",
        },
        "user_modified": content_origin(item, events) != "te_original",
        "candidate_skill_name": item["skill_name"], "proposed_action": item["proposed_action"],
        "candidate_revision": item["revision"], "review_status": item["status"],
        "publication_pending": False,
        "replay_verdict": item["verdict"], "recommended_publish": (
            item["verdict"] == "accept"
            and ((item.get("evaluation") or {}).get("replay") or {}).get("validation_method") != "experience_review"
        ),
        "feedback": feedback(item, events), "evaluation": item["evaluation"],
        "published_version": item.get("published_version"),
        "decision": item["decision"], "validation_job_id": item["validate_task_id"],
        "created_at": item["created_at"].isoformat(), "updated_at": item["updated_at"].isoformat(),
        "decided_at": item["decided_at"].isoformat() if item["decided_at"] else "",
    }
    for key in ("session_evidence", "replay_cases", "evolution_context", "change_group_manifest", "change_selection"):
        payload.pop(key, None)
    if item["status"] == "published":
        payload["publication"] = await candidate_publication(conn, tx, item, events, historical=True)
        if payload["decision"].get("mode") == "force":
            decision = {**payload["decision"], "mode": "confirm"}
            if decision.get("validation_verdict") == "not_run":
                decision.pop("validation_verdict")
            decision.pop("operator_decision", None)
            payload["decision"] = decision
    if not compact:
        from team_skills.evolution.rebase import current_baseline, same_identity

        cloud = snapshot(tx)
        origin = detail.get("baseline_identity") or {}
        head = None
        if item["status"] == "open":
            if cloud and origin:
                head = next((entry for entry in cloud.entries if entry["name"] == item["skill_name"]
                             and same_identity(item, entry)), None)
            elif not cloud or item["skill_name"] not in cloud.ambiguous:
                head = await SkillLibraryRepository(tx).get_skill(conn, item["skill_name"], include_deleted=True)
        if (item["status"] == "open" and head and same_identity(item, head)
                and not current_baseline(item, head)):
            payload["latest_base_version"] = head["version"]
            payload["recommended_publish"] = False
        payload["evaluation"] = (
            {**item["evaluation"], "cached": True} if include_replay and item["evaluation"]
            else detail_evaluation(item["evaluation"])
        )
        if payload.get("latest_base_version") and payload["evaluation"]:
            payload["evaluation"]["recommended_publish"] = False
        if (payload["evaluation"] or {}).get("replay", {}).get("validation_method") == "experience_review":
            payload["evaluation"] = {**payload["evaluation"], "recommended_publish": False}
    if not include_replay and isinstance(payload.get("decision"), dict):
        payload["decision"] = {
            key: value for key, value in payload["decision"].items() if key != "evaluation"
        }
    if item["status"] == "validating":
        from team_skills.evolution.repository import EvolutionRepository
        command = await EvolutionRepository(tx).command(conn, item["validate_task_id"])
        task = await WorkerTaskRepository(tx).get(conn, task_id=item["validate_task_id"])
        failed = task is not None and task["status"] in {"failed", "cancelled"}
        if failed:
            payload["review_status"] = "open"
            payload["operation_error"] = {
                "job_id": task["task_id"], "status": task["status"], "code": task["error_code"],
                "phase": "publish" if (command and command["payload"].get("mode") in {"confirm", "force"}
                                      or task["kind"] == "ma.skill") else "evaluate",
            }
        payload["publication_pending"] = not failed and (
            (command is not None and command["payload"].get("mode") in {"confirm", "force"})
            or item["decision"].get("status") == "accepted"
        )
        if not failed and not payload["publication_pending"]:
            frozen = command["payload"].get("detail", detail) if command else detail
            history = EvolutionRepository(tx)
            assessment = (await history.branch(conn, item["validate_task_id"], "replay_assessment")
                          or await history.branch(conn, item["validate_task_id"], "assessment"))
            method = (assessment or {}).get("method")
            if method == "experience_review":
                method = None
            payload["replay_progress"] = {
                "total": 1 if method == "candidate_execution" and frozen.get("replay_cases")
                else len(frozen.get("replay_cases") or []),
                "validation_method": method,
                **({"waiting_for_ma": True} if task and task["error_code"] == "ma_replay_waiting" else {}),
                **await ReplayRepository(tx).progress(conn, "skill", item["validate_task_id"]),
            }
            payload["replay_sampling"] = frozen.get("replay_sampling") or {}
    if compact:
        if "routing_merge" in payload:
            payload["routing_merge"] = {**payload["routing_merge"], "route_checks": []}
        for key in ("bundle_diff", "skill_diff", "file_changes", "candidate_skill", "current_skill",
                    "candidate_skill_md", "current_skill_md"):
            payload.pop(key, None)
        payload["evaluation"] = compact_evaluation(item["evaluation"])
        paths = item.get("changed_paths")
        if isinstance(paths, str):
            import json

            paths = json.loads(paths)
        payload["changed_paths"] = paths or (detail.get("static_validation") or {}).get("changed_files") or []
    else:
        bundle = await repo.read_bundle(conn, item["candidate_id"])
        baseline = await candidate_baseline_bundle(conn, tx, item)
        diff = diff_skill_bundles(baseline, bundle)
        payload.update(
            source_datasets=await DatasetRepository(tx).candidate_sources(conn, item["candidate_id"], item["revision"]),
            candidate_skill=skill_payload(item["skill_name"], bundle, include_bundle=include_replay),
            current_skill=skill_payload(item["skill_name"], baseline, include_bundle=include_replay),
            candidate_skill_md=bundle["SKILL.md"].decode(),
            current_skill_md=baseline.get("SKILL.md", b"").decode(),
            bundle_diff=diff,
            skill_diff=next((f.get("diff", "") for f in diff["files"] if f["path"] == "SKILL.md"), ""),
        )
        payload["change_selections"] = [
            {**event["detail"]["change_selection"], "revision": event["revision"],
             "actor": event["actor"], "at": event["created_at"].isoformat()}
            for event in events if event["detail"].get("change_selection")
        ]
        if item["status"] == "open" and (detail.get("change_group_manifest") or detail.get("experience_batch")):
            payload["change_groups"] = await asyncio.to_thread(candidate_review_groups, detail, baseline, bundle)
    if disabled_replay is not None:
        paths = (item.get("validation_paths") or payload.get("changed_paths") or []) if compact else [
            f["path"] for f in diff["files"] if f["status"] != "unchanged"]
        needs_execution = not (paths and all(map(experience_path, paths)))
        ids = validation_connections(item) if disabled_replay and needs_execution else set()
        payload["replay_blockers"] = [{"connection_id": k, "name": disabled_replay[k]}
                                      for k in sorted(ids & disabled_replay.keys())]
    return payload


async def version_context(conn, tx, name: str, version: int, *, provenance: dict | None = None) -> dict:
    repo = CandidateRepository(tx)
    candidate_id = (provenance or {}).get("candidate_id")
    if not candidate_id:
        return {}
    row = await conn.fetchrow(
        f"SELECT candidate_id FROM {tx.pool.schema}.skill_candidates "
        "WHERE skill_name=$1 AND published_version=$2 AND status='published' "
        "AND candidate_id=$3", name, version, candidate_id,
    )
    if not row:
        return {}
    payload = await candidate_payload(conn, tx, await repo.require(conn, row["candidate_id"]))
    return {
        key: payload.get(key) for key in (
            "job_id", "candidate_revision", "proposed_action", "base_version", "baseline", "user_modified",
            "rationale", "edit_summary",
            "evidence_classification", "decision", "evaluation", "skill_diff", "bundle_diff", "static_validation",
            "publication",
        )
    }

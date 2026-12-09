"""Frozen Skill replay history, independent of the live Candidate review state."""
from .historical import baseline_result
from .hooks import RUNTIME_METRICS
from .repository import ReplayRepository


def members(row):
    if revisions := row.get("revisions"):
        return [{"skill_name": name, "revision": value.get("revision"), "candidate_id": value.get("id"),
                 "tree_sha256": value.get("tree")} for name, value in revisions.items()]
    return [{"skill_name": name, "revision": row.get("candidate_revision"),
             "candidate_id": row.get("candidate_id")} for name in row.get("skill_ids") or [row["subject_id"]]]


async def skill_history(conn, services, *, limit, offset, candidate_id=""):
    rows = await ReplayRepository(services.tx).skill_history(
        conn, limit=limit + 1, offset=offset, candidate_id=candidate_id,
    )
    runs = []
    for row in rows[:limit]:
        task = await services.tasks.get(conn, task_id=row["run_id"]) if not row["finished_at"] else None
        runs.append({
            **{key: row[key] for key in ("run_id", "subject_id", "created_at", "finished_at", "verdict")},
            "title": row["case_name"] or row["subject_id"], "treatment": row["treatment"],
            "status": row["result_status"] or (task or {}).get("status") or "unknown",
            "members": members(row),
        })
    return {"runs": runs, "has_more": len(rows) > limit}


async def daily_replays(conn, services, *, start, end, limit, offset):
    repo = ReplayRepository(services.tx)
    rows = await repo.daily_skill_runs(conn, limit=limit + 1, offset=offset, start=start, end=end)
    runs = []
    for row in rows[:limit]:
        record = await repo.get(conn, "skill", row["run_id"])
        if run := report_replay(record):
            for case in run["cases"]:
                case.pop("checks")
            runs.append(run)
    return {"replays": runs, "has_more": len(rows) > limit}


def _assessed(side):
    report = side.get("checklist_report") or {}
    items = report.get("items") or []
    if (side.get("ok") is not True or not report.get("judge") or report["judge"] in {"unavailable", "not_run"}
            or report.get("external_blocked") or report.get("unassessed_count") or not items
            or len(items) != report.get("total")):
        return None
    if any(not item.get("id") or type(item.get("satisfied")) is not bool
           or not str(item.get("text") or "").strip() or not str(item.get("evidence") or "").strip()
           for item in items):
        return None
    by_id = {item["id"]: item for item in items}
    if len(by_id) == len(items) and sum(item["satisfied"] for item in items) == report.get("satisfied_count"):
        return by_id
    return None


def report_replay(row):
    """Project only finalized, like-for-like requirement observations for the daily report."""
    result = row["result"] or {}
    replay = result.get("replay") or result
    if not row["finished_at"] or replay.get("status") != "evaluated":
        return None
    payload = row["input"]
    spec, job = payload.get("spec") or {}, payload.get("job") or {}
    metadata, branches = spec.get("metadata") or {}, spec.get("branches") or {}
    pairs = replay.get("cases") or []
    inputs = (spec.get("dataset") or {}).get("cases") or job.get("replay_cases") or []
    if not pairs or len(pairs) != len(inputs):
        return None
    input_by_id = {case["case_id"]: case for case in inputs}
    comparisons = (replay.get("comparison") or {}).get("cases") or []
    by_comparison = {value.get("case_id"): value for value in comparisons}
    cases, seen = [], set()
    for pair in pairs:
        case_id = inputs[0]["case_id"] if len(inputs) == 1 else pair.get("case_id") or pair.get("evidence_window")
        if case_id not in input_by_id or case_id in seen:
            return None
        seen.add(case_id)
        case = input_by_id[case_id]
        before, after = (pair.get(key) or {} for key in ("baseline", "candidate"))
        historical = before.get("source") == "original_session"
        comparison = by_comparison.get(case_id) or replay.get("comparison") or {}
        if historical:
            if before.get("status") != "historical" or comparison.get("basis") != "historical_checklist":
                return None
        elif (before.get("status") not in {"completed", "checklist_incomplete"}
              or (comparison.get("winner") in {None, "inconclusive"} and comparison.get("basis") not in {
                  "neither_completed_checklist", "efficiency_evidence_unavailable",
              })):
            return None
        if after.get("status") not in {"completed", "checklist_incomplete"}:
            return None
        a, b = _assessed(before), _assessed(after)
        expected = {check["id"]: check["text"] for check in case.get("checks") or []}
        if not a or not b or set(a) != set(b) or (expected and set(a) != set(expected)):
            return None
        if any(a[key]["text"] != b[key]["text"] or (expected and a[key]["text"] != expected[key]) for key in a):
            return None
        sides = [_branch(side) for side in (before, after)]
        for side in sides:
            for key in ("error", "final_response"):
                side.pop(key)
            side["checklist_report"] = {key: side["checklist_report"][key] for key in ("total", "satisfied_count")}
        if sides[0]["session_id"] and sides[0]["session_id"] == sides[1]["session_id"]:
            return None
        cases.append({
            "case_id": case_id, "title": (case.get("metadata") or {}).get("name"),
            "baseline": sides[0], "candidate": sides[1],
            "checks": [{"text": a[key]["text"], "before": a[key]["satisfied"], "after": b[key]["satisfied"],
                        "before_evidence": a[key]["evidence"], "after_evidence": b[key]["evidence"]} for key in a],
        })
    baseline = (branches.get("baseline") or {}).get("revision") or (job.get("baseline_ref") or {}).get("revision")
    baseline_versions = metadata.get("skill_versions") or (
        {row["subject_id"]: baseline} if baseline not in (None, "", "None", 0, "0") else {}
    )
    return {
        **{key: row[key] for key in ("run_id", "subject_id", "created_at", "finished_at")},
        "title": cases[0]["title"] or row["subject_id"], "status": "evaluated", "verdict": replay.get("verdict"),
        "baseline_versions": baseline_versions, "cases": cases,
        "members": members({
            "subject_id": row["subject_id"], "skill_ids": (spec.get("subject") or {}).get("ids"),
            "revisions": metadata.get("candidate_revisions"), "candidate_id": job.get("job_id"),
            "candidate_revision": job.get("candidate_revision") or (branches.get("candidate") or {}).get("revision"),
        }),
    }


def _branch(side):
    if not side:
        return None
    conversations = side.get("interactions") or []
    final = side.get("final_response") or side.get("response") or side.get("response_text") or (
        conversations[-1].get("response", "") if conversations else ""
    )
    report = side.get("checklist_report") or {}
    session_id = (side.get("execution_snapshot") or {}).get("session_id") or side.get("session_id")
    return {
        **{key: side.get(key) for key in (
            "status", "source", "error", "interaction_turns", "tool_call_count", "total_tokens",
        )},
        **({"metrics_missing": side["metrics_missing"]} if side.get("metrics_missing") else {}),
        "session_id": session_id,
        "final_response": final[-6000:] if isinstance(final, str) else "",
        "checklist_report": {key: report[key] for key in (
            "total", "satisfied_count", "unassessed_count", "items", "positive_observations",
        ) if key in report},
    }


def _pending_candidate(pair, checkpoint):
    state = checkpoint.get("_historical_state") or {}
    rounds = state.get("rounds") or []
    if not state:
        return pair
    return {
        **(pair or {}), "interaction_turns": len(rounds),
        "final_response": rounds[-1]["response"] if rounds else "",
        **{key: sum(r["metrics"][key] for r in rounds) for key in RUNTIME_METRICS
           if rounds and all(key in r.get("metrics", {}) for r in rounds)},
    }


async def skill_history_detail(conn, services, row):
    payload = row["input"]
    spec, job = payload.get("spec") or {}, payload.get("job") or {}
    job_cases = job.get("replay_cases") or []
    inputs = (spec.get("dataset") or {}).get("cases") or job_cases
    result = row["result"] or {}
    replay = result.get("replay") or result
    pairs = replay.get("cases") or []
    by_case = {pair["case_id"]: pair for pair in pairs if pair.get("case_id")}
    repo = ReplayRepository(services.tx)
    checkpoints = await repo.cases(conn, "skill", row["run_id"])
    task = await services.tasks.get(conn, task_id=row["run_id"])
    cases = []
    for case in inputs:
        cid = case["case_id"]
        checkpoint = checkpoints.get(cid) or {}
        pair = by_case.get(cid) or next(iter(checkpoint.get("cases") or []), {})
        if len(inputs) == len(pairs) == 1:
            pair = pairs[0]
        provenance = case.get("provenance") or {}
        baseline = pair.get("baseline")
        if (not baseline and provenance.get("baseline_mode") == "original_session"
                and provenance.get("session_snapshot")):
            baseline = baseline_result(case)
        baseline = _branch(baseline)
        candidate = _branch(_pending_candidate(pair.get("candidate"), checkpoint))
        if candidate and candidate["session_id"] and (
            candidate["session_id"] in {provenance.get("session_id"), provenance.get("native_session_id")}
            or candidate["session_id"] == (baseline or {}).get("session_id")
        ):
            candidate["session_id"] = None
        cases.append({
            "case_id": cid, "title": (case.get("metadata") or {}).get("name"), "query": case.get("query"),
            "baseline": baseline, "candidate": candidate,
        })
    candidate = (spec.get("branches") or {}).get("candidate") or {}
    return {
        **{key: row[key] for key in ("run_id", "subject_id", "created_at", "finished_at")},
        "treatment": candidate.get("revision"), "verdict": replay.get("verdict"),
        "status": result.get("status") or (task or {}).get("status") or "unknown",
        "reason": replay.get("reason") or (task or {}).get("error_code"),
        "members": members({
            "subject_id": row["subject_id"], "skill_ids": (spec.get("subject") or {}).get("ids"),
            "revisions": (spec.get("metadata") or {}).get("candidate_revisions"),
            "candidate_id": job.get("job_id"), "candidate_revision": job.get("candidate_revision"),
        }),
        "cases": cases,
    }

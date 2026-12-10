"""Evidence-based selection and review, executed only by the existing Worker."""
from __future__ import annotations

import difflib
import json

from team_replay._util import stable_hash
from team_skills.config import DEFAULT_SKILLS_CONFIG
from team_skills.evolution.source_context import source_contract
from teamEvolver.prompt_runtime import selected
from teamEvolver.prompts.skills.evolution import (
    ASSESSMENT_SYSTEM as SYSTEM,
)

REPLAY_METHODS = {"candidate_execution", "full_ab"}
METHODS = REPLAY_METHODS | {"auto"}


def review_input(job, evidence, requested_method):
    before = {f["path"]: f for f in ((job.get("current_skill") or {}).get("bundle") or {}).get("files", [])}
    after = {f["path"]: f for f in (job.get("candidate_skill", {}).get("bundle") or {}).get("files", [])}
    changes, remaining, truncated = [], 96000, False
    for path in sorted(set(before) | set(after)):
        old, new = before.get(path, {}), after.get(path, {})
        if old == new:
            continue
        try:
            if any(f.get("encoding", "utf-8") != "utf-8" for f in (old, new)):
                raise ValueError("binary file")
            a = old.get("content", "")
            b = new.get("content", "")
            text = "".join(difflib.unified_diff(a.splitlines(True), b.splitlines(True),
                                              fromfile=path, tofile=path))
        except (UnicodeError, ValueError):
            text = "[binary or unavailable content]"
            truncated = True
        raw = text.encode()
        truncated |= len(raw) > remaining
        changes.append({"path": path, "diff": raw[:remaining].decode(errors="replace")})
        remaining = max(0, remaining - len(raw))
    contracts, refs = {}, []
    for e in evidence:
        if not isinstance(e, dict):
            continue
        contract = source_contract(e)
        key = stable_hash(contract) if contract else None
        if key is not None:
            contracts.setdefault(key, contract)
        refs.append({
            "id": str(e.get("session_id") or e.get("id") or ""),
            "summary": str(e.get("_summary") or e.get("summary") or e.get("reason") or "")[:6000],
            "source_contract_ref": key,
        })
    cases = [{
        "case_id": case["case_id"], "query": case["query"], "checks": case["checks"],
        "materials": [{k: m.get(k) for k in ("path", "sha256", "size")} for m in case.get("materials", [])],
        "execution_available": case["case_id"] not in job.get("ma_errors", {}),
    } for case in job.get("replay_cases") or []]
    current_entry = before.get("SKILL.md", {}).get("content", "")
    truncated |= len(current_entry.encode()) > 64000
    return {"requested_method": requested_method, "changes": changes, "truncated": truncated,
            "current_skill_instructions": current_entry.encode()[:64000].decode(errors="replace"),
            "current_asset_paths": sorted(before), "candidate_asset_paths": sorted(after),
            "source_contracts": contracts, "evidence": refs, "cases": cases, "rationale": job.get("rationale", "")}


async def assess(job, *, evidence, requested_method, client,
                 timeout_seconds=DEFAULT_SKILLS_CONFIG["assessment_timeout_seconds"]):
    payload = review_input(job, evidence, requested_method)
    raw = await client.chat(
        [{"role": "system", "content": selected("candidate_assess", SYSTEM)},
         {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
        max_tokens=8192, response_format={"type": "json_object"},
        trace_name="skill.candidate.assessment",
        total_timeout_seconds=timeout_seconds,
    )
    result = json.loads(raw)
    if not isinstance(result, dict) or result.get("method") not in REPLAY_METHODS:
        raise ValueError("Invalid candidate assessment method")
    if requested_method != "auto" and result["method"] != requested_method:
        raise ValueError("Assessment did not respect the requested method")
    if result.get("verdict") not in {"accept", "reject", "inconclusive"}:
        raise ValueError("Invalid candidate assessment verdict")
    if any(not isinstance(result.get(k), str) or not result[k].strip() for k in ("reason", "scope")):
        raise ValueError("Assessment requires a reason and explicit scope")
    refs = result.get("evidence_refs")
    available = {e["id"] for e in payload["evidence"] if e["id"]}
    if not isinstance(refs, list) or any(not isinstance(r, str) or r not in available for r in refs):
        raise ValueError("Assessment contains unavailable Evidence references")
    issues = result.get("issues")
    if not isinstance(issues, list) or any(not isinstance(issue, str) for issue in issues):
        raise ValueError("Assessment issues must be a list of strings")
    if result["method"] == "candidate_execution":
        case = next((c for c in job.get("replay_cases", []) if c["case_id"] == result.get("case_id")), None)
        checks = result.get("check_ids")
        if (not case or not isinstance(checks, list) or not checks
                or len(set(checks)) != len(checks)
                or any(c not in {r["id"] for r in case["checks"]} for c in checks)):
            raise ValueError("Candidate execution requires an existing Case and Checklist scope")
    return {**result, "input_hash": stable_hash(payload), "source": "model",
            "timeout_seconds": timeout_seconds}


def assessment_gate(evaluation):
    method = evaluation.get("validation_method")
    if method is not None and method not in REPLAY_METHODS:
        return False
    if method == "candidate_execution":
        return ((evaluation.get("basic_validation") or {}).get("status") == "passed"
                and evaluation.get("candidate_completed", 0) >= 1)
    return (evaluation.get("runtime_gate") or {}).get("status") == "passed"

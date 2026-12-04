"""Keep generated Case history as local deduplication metadata, never scenario facts."""

from __future__ import annotations

import hashlib
import json

from teamEvolver.prompts.mining.cases import (
    CASE_ACTOR_IDENTITY_RULE,
    CASE_CANDIDATE_ANCHOR,
    CASE_COVERAGE_ANCHOR,
    CASE_COVERAGE_RULE,
    CASE_NARRATIVE_ANCHOR,
    CASE_NARRATIVE_RULE,
    CASE_PREVIOUS_QUERY_RULE,
)

CASE_NARRATIVE_PROTOCOL = "te-source-bound-case-context.v1"
CASE_CONTEXT_BATCH_STAGE = "case_batch_source_bound"
CASE_CONTEXT_GROUP_STAGE = "case_group_source_bound"


def source_bound_case_rules(rules: str) -> str:
    """Render a new version only; accepted compilers retain the original bytes."""
    start = rules.index(CASE_COVERAGE_ANCHOR)
    end = rules.index(CASE_CANDIDATE_ANCHOR, start)
    rules = rules[:start] + CASE_COVERAGE_RULE + (
        CASE_PREVIOUS_QUERY_RULE
    ) + rules[end:]
    rules = rules.replace(CASE_NARRATIVE_ANCHOR, CASE_NARRATIVE_RULE)
    return rules + "\nCase context protocol: " + CASE_NARRATIVE_PROTOCOL + "."


def case_history_controls(cases: list[dict]) -> dict:
    """Preserve identity and whole-query fingerprints without exposing other customers' narratives."""
    return {
        "case_narrative_protocol": CASE_NARRATIVE_PROTOCOL,
        "case_narrative_rule": CASE_NARRATIVE_RULE,
        "scenario_binding_policy": "te-case-scenario-binding.v1",
        "actor_identity_policy": "te-case-role-identity.v1",
        "actor_identity_rule": CASE_ACTOR_IDENTITY_RULE,
        "previous_queries": [],
        "previous_queries_omitted": bool(cases),
        "previous_query_fingerprints": [
            {"case_id": row["case_id"], "query_sha256": hashlib.sha256(row["query"].encode("utf-8")).hexdigest()}
            for row in cases
        ],
        "complete_previous_cases_archived": True,
        "duplicate_queries_checked_by_host": True,
    }


def compact_history_controls(controls: dict) -> bool:
    """Drop only the optional per-Case projection when source and repair diagnostics need the budget."""
    fingerprints = controls.get("previous_query_fingerprints")
    if not fingerprints:
        if controls.pop("previous_query_fingerprints_sha256", None):
            return True  # Full historical Cases and their fingerprints remain computable from the local ledger.
        return False
    canonical = json.dumps(fingerprints, ensure_ascii=False, separators=(",", ":"))
    controls["previous_query_fingerprints_sha256"] = hashlib.sha256(canonical.encode()).hexdigest()
    controls["previous_query_fingerprints_count"] = len(fingerprints)
    controls["previous_query_fingerprints_omitted"] = True
    controls["previous_query_fingerprints"] = []
    return True

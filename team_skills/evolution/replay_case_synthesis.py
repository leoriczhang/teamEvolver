"""Cross-Session synthesis of Candidate Replay Cases."""
from __future__ import annotations

import copy
from collections.abc import Mapping
from itertools import product

from openai import APIError

from team_replay.datasets.delivery_admission import admit_delivery_session
from team_replay.datasets.historical import HistoricalSourceExcluded, has_input_materials, historical_case
from team_replay.datasets.synthesis import synthesize_evolution_datasets
from teamEvolver.prompts.replay.templates import (
    CASE_SYNTHESIS_RETRY_RULE,
)

from .session_processing import independent_session_id

CURRENT_CASE_COUNT = 2
MIN_CHECKS = 6
MAX_CHECKS = 8
MIN_SOURCE_SESSIONS = 2
SYNTHESIS_ATTEMPTS = 3


class CrossSessionCaseSynthesisError(ValueError):
    pass


class LLMCrossSessionCaseSynthesizer:
    def __init__(self, llm):
        self.llm = llm

    async def __call__(self, *, skill_name, sessions, candidate_skill, evidence_context):
        from .source_context import contract_card
        context = copy.deepcopy(dict(evidence_context or {}))
        methods = context.get("corroborated_methodologies") or []
        native = [s for s in sessions if (s.get("runtime") or {}).get("type") == "managed-agents"
                  and (s.get("runtime_context") or {}).get("source_session_id") and s.get("turns")]
        if native:
            return await self._historical(skill_name, native, methods, context)
        if context.get("require_methodology_coverage") and len(methods) > 6:
            cases = []
            for start in range(0, len(methods), 6):
                cases.extend(await self(
                    skill_name=skill_name, sessions=sessions, candidate_skill=candidate_skill,
                    evidence_context={**context, "corroborated_methodologies": methods[start:start + 6]},
                ))
            if len({case["case_id"] for case in cases}) != len(cases):
                raise CrossSessionCaseSynthesisError("Replay Cases must be distinct across methodology batches")
            return cases
        case_count = CURRENT_CASE_COUNT
        if context.get("require_methodology_coverage"):
            case_count = max(case_count, len(methods))
        context["source_contracts"] = contract_card(sessions)
        for attempt in range(SYNTHESIS_ATTEMPTS):
            generated = await synthesize_evolution_datasets(
                self.llm,
                skill_name=skill_name,
                sessions=sessions,
                candidate_skill=candidate_skill,
                evidence_context=context,
                case_count=case_count,
                min_requirements=MIN_CHECKS,
                max_requirements=MAX_CHECKS,
                min_source_sessions=MIN_SOURCE_SESSIONS,
                batch_size=2,
            )
            try:
                return hydrate_cross_session_cases(
                    generated, sessions, skill_name=skill_name, methodologies=context.get("corroborated_methodologies"),
                    require_methodology_coverage=bool(context.get("require_methodology_coverage")),
                    require_distinct_runtime_sources=bool(context.get("require_distinct_runtime_sources")),
                    case_count=case_count,
                )
            except CrossSessionCaseSynthesisError as exc:
                if attempt + 1 == SYNTHESIS_ATTEMPTS:
                    raise
                context["dataset_validation_feedback"] = {
                    "attempt": attempt + 1,
                    "error": str(exc),
                    "valid_case_count": len(generated),
                    "instruction": (
                        CASE_SYNTHESIS_RETRY_RULE.format(case_count=case_count)
                    ),
                }

    async def _historical(self, skill_name, sessions, methods, context):
        ranked = sorted(sessions, key=_runtime_rank)
        admission = {}
        excluded = set()

        async def eligible(source):
            sid = source["session_id"]
            if sid not in admission:
                try:
                    admission[sid] = None if has_input_materials(source) else await admit_delivery_session(
                        self.llm, source,
                    )
                except (ValueError, TimeoutError, RuntimeError, APIError):
                    admission[sid] = None
            return admission[sid]

        async def build(source, method):
            sid = source["session_id"]
            if sid in excluded or not await eligible(source):
                return None
            try:
                case = await historical_case(self.llm, source, skill_name, methodology_id=method)
            except HistoricalSourceExcluded:
                excluded.add(sid)
                return None
            except (ValueError, TimeoutError, RuntimeError, APIError) as exc:
                raise CrossSessionCaseSynthesisError("Could not verify the final delivery Checklist") from exc
            case["provenance"]["delivery_admission"] = admission[sid]
            return case

        cases = []
        seen = set()
        for method in methods:
            supported = {item["session_id"] for item in method.get("evidence") or []}
            matching = [s for s in ranked if s["session_id"] in supported]
            matching.sort(key=lambda s: independent_session_id(s) in seen)
            for source in matching:
                case = await build(source, method["methodology_id"])
                if case:
                    cases.append(case)
                    seen.add(independent_session_id(source))
                    break
            else:
                if context.get("require_methodology_coverage"):
                    raise CrossSessionCaseSynthesisError(
                        "Selected method has no self-contained text Session with three deliveries",
                    )
        for source in ranked:
            if len(cases) >= CURRENT_CASE_COUNT:
                break
            independent = independent_session_id(source)
            if independent in seen:
                continue
            case = await build(source, "")
            if case:
                cases.append(case)
                seen.add(independent)
        if not cases:
            raise CrossSessionCaseSynthesisError("No self-contained text Session with three deliveries")
        return cases


def _runtime_rank(source):
    runtime = source.get("runtime") or {}
    if runtime.get("type") != "managed-agents":
        return 0
    if runtime.get("snapshot_missing"):
        return 3
    if not runtime.get("agent_graph") or not runtime.get("environment") or runtime.get("materials_missing"):
        return 2
    return 1


def hydrate_cross_session_cases(cases, sessions, *, skill_name, methodologies=None,
                                require_methodology_coverage=False, require_distinct_runtime_sources=False,
                                case_count=CURRENT_CASE_COUNT):
    if len(cases) != case_count:
        raise CrossSessionCaseSynthesisError(
            f"Skill Candidate requires {case_count} cross-Session Replay Cases; received {len(cases)}",
        )
    sources = {
        str(session.get("session_id") or ""): session
        for session in sessions if str(session.get("session_id") or "").strip()
    }
    prepared = []
    by_method = {m["methodology_id"]: {r["session_id"] for r in m["evidence"]} for m in methodologies or []}
    for raw in cases:
        case = copy.deepcopy(dict(raw))
        provenance = case.setdefault("provenance", {})
        source_ids = list(dict.fromkeys(
            str(value or "").strip() for value in provenance.get("session_ids") or []
            if str(value or "").strip() in sources
        ))
        if len({independent_session_id(sources[ident]) for ident in source_ids}) < MIN_SOURCE_SESSIONS:
            raise CrossSessionCaseSynthesisError("each current Replay Case requires at least two source Sessions")
        if by_method and not set(source_ids) <= by_method.get(provenance.get("methodology_id"), set()):
            raise CrossSessionCaseSynthesisError("Replay Case must cite Sessions supporting its methodology_id")
        material_sources = {m.get("source_session_id") for m in case.get("materials") or []}
        representatives = sorted(
            (sources[sid] for sid in source_ids if sources[sid].get("turns")),
            key=lambda s: (_runtime_rank(s), s["session_id"] not in material_sources),
        )
        if not representatives:
            raise CrossSessionCaseSynthesisError("Replay Case has no executable source Session")
        checks = case.get("checks") if isinstance(case.get("checks"), list) else []
        if not MIN_CHECKS <= len(checks) <= MAX_CHECKS:
            raise CrossSessionCaseSynthesisError("current Replay Case Checklist must contain 6..8 items")
        if require_distinct_runtime_sources:
            representatives = [s for s in representatives if _runtime_rank(s) < 2]
            matching = [s for s in representatives if s["session_id"] in material_sources]
            if matching:
                representatives = matching
            if not representatives:
                raise CrossSessionCaseSynthesisError("Replay Case has no complete executable source Session")
        prepared.append((case, source_ids, representatives))
    chosen = [options[0] for _, _, options in prepared]
    if require_distinct_runtime_sources and len({independent_session_id(s) for s in chosen}) < 2:
        # Cases can cite the same pair in the same order. Pick a distinct
        # representative from their own evidence without changing the Cases.
        chosen_pair = next((
            (i, j, left, right)
            for i, (_, _, left_set) in enumerate(prepared)
            for j, (_, _, right_set) in enumerate(prepared[i + 1:], i + 1)
            for left, right in product(left_set, right_set)
            if independent_session_id(left) != independent_session_id(right)
        ), None)
        if chosen_pair is None:
            raise CrossSessionCaseSynthesisError("Replay Cases need two distinct executable source Sessions")
        i, j, left, right = chosen_pair
        chosen[i], chosen[j] = left, right
    hydrated = []
    for (case, source_ids, _), representative in zip(prepared, chosen):
        provenance = case["provenance"]
        runtime_context = (
            representative.get("runtime_context")
            if isinstance(representative.get("runtime_context"), Mapping)
            else {}
        )
        provenance.update({
            "session_ids": source_ids,
            "session_id": str(representative.get("session_id") or ""),
            "turn_num": 1,
            "session_snapshot": {
                key: copy.deepcopy(representative[key])
                for key in ("session_id", "turns", "runtime", "runtime_context", "source")
                if key in representative
            },
            "source_runtime": copy.deepcopy(
                representative.get("runtime") or {"type": representative.get("source", "")}
            ),
            "source_runtime_context": copy.deepcopy(runtime_context),
            "evidence_window": "recent",
            "synthesis_mode": "cross_session",
        })
        case["skill_ids"] = [skill_name]
        hydrated.append(case)
    if require_methodology_coverage and {
        case["provenance"].get("methodology_id") for case in hydrated
    } != set(by_method):
        raise CrossSessionCaseSynthesisError("Replay Cases must cover every methodology selected by the proposal")
    return hydrated

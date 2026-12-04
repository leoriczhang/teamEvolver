"""Inline references in the prose fields displayed by the TE console."""

from teamEvolver.prompts.skills.evolution import ENTITY_REFERENCE_HEADING, ENTITY_REFERENCE_TEMPLATE

_FIELDS = {
    "analyze_session": "summary、classification.reason、judge.rationale、judge.reasons",
    "evolve_skill": "rationale、file_changes 的 reason",
    "create_skill": "rationale、file_changes 的 reason",
    "merge": "rationale、file_changes 的 reason",
}

def entity_reference_addendum(stage_id: str, prompt: str) -> str:
    fields = _FIELDS.get(stage_id)
    if not fields or ENTITY_REFERENCE_HEADING in prompt:
        return ""
    return ENTITY_REFERENCE_TEMPLATE.format(heading=ENTITY_REFERENCE_HEADING, fields=fields)


def with_entity_references(stage_id: str, prompt: str) -> str:
    addendum = entity_reference_addendum(stage_id, prompt)
    return f"{prompt}\n\n{addendum}" if addendum else prompt

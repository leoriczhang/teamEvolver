"""Adapt the Skill Evolution planner stages to the Worker planning interface."""

import json

from .kernel.enums import NO_SKILL_KEY


class LLMSkillPlanner:
    """Adapter to the existing LLM planner; no server, storage or lifecycle."""
    def __init__(self, llm):
        self.llm = llm

    async def __call__(self, *, name, sessions, current, names, context, config, library_reader,
                       candidate_reader=None):
        from team_skills.evolution.owned_failures import plan_owned_failure
        from team_skills.evolution.stages.execute import (
            _llm_trace_kwargs,
            _stage_call_options,
            create_skill_from_sessions,
            evolve_skill_from_sessions,
        )

        if name == NO_SKILL_KEY:
            return await create_skill_from_sessions(
                self.llm, sessions, names, evolution_context=context, library_reader=library_reader,
                candidate_reader=candidate_reader,
            )
        if current and (findings := context.get("repeated_owned_failures")):
            from team_skills.evolution.source_context import contract_card, current_prompt_card

            contract = context.get("_ma_current_skill_prompt")
            source_prompt = (current_prompt_card(contract) + "\n\n" + contract_card(sessions)
                             if contract else "")
            proposal = await plan_owned_failure(
                self.llm, name, current, findings,
                call_options=_stage_call_options("evolve_skill", temperature=0.2),
                trace_kwargs=_llm_trace_kwargs("owned_failure_repair", skill_name=name, sessions=sessions),
                **({"source_prompt_context": source_prompt} if source_prompt else {}),
            )
            if proposal:
                return proposal
            if context.get("owned_failure_identity_limited") and not (
                context.get("methodology_identity_limited") or context.get("experience_identity_limited")
            ):
                return None
        return await evolve_skill_from_sessions(
            self.llm, name, sessions, current, names, evolution_context=context,
            candidate_reader=candidate_reader, bundle_contract=config.bundle_edit_options,
        )

    async def merge(self, target, sources, *, context, config=None):
        from team_skills.evolution.stages.execute import execute_merge
        return await execute_merge(
            self.llm, target,
            {"name": target["name"], "content": json.dumps(sources, ensure_ascii=False)},
            evolution_context=context,
        )

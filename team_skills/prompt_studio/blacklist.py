"""Shared prompt configuration and the review-feedback draft operation."""

import json

from team_skills.evolution.agent.contract import extract_json_object
from teamEvolver.observability.langfuse import private_trace_content
from teamEvolver.prompts.skills.blacklist import DRAFT_SYSTEM

STAGE = "evolution_blacklist"
ENABLED = "evolution_blacklist_enabled"
DRAFT_OPERATION = "evolution_blacklist_draft"
MAX_PROMPT_CHARS = 6000
TARGET_STAGES = frozenset({
    "evolve_skill", "create_skill", "merge", "failure_repair",
    "experience_auto", "experience_manual", "experience_rewrite",
    "experience_merge", "experience_compose", "experience_rescan",
})


def inject(stage, text, config, default):
    if stage not in TARGET_STAGES or config.get(ENABLED) is not True:
        return text
    block = config.get("prompt_overrides", {}).get(STAGE, default).strip()
    return f"{text}\n\n## 进化黑名单（适用于当前任务）\n{block}" if block else text


async def draft(llm, payload):
    config = payload["config"]
    current = config["prompt_snapshot"][STAGE]
    rows = payload["rejections"]
    with private_trace_content(True):
        raw = await llm.chat([
            {"role": "system", "content": DRAFT_SYSTEM},
            {"role": "user", "content": json.dumps(
                {"current_prompt": current["text"], "rejections": rows}, ensure_ascii=False,
            )},
        ], temperature=0, max_tokens=8192, trace_name="team_skills.evolution.blacklist_draft")
    try:
        parsed = json.loads(extract_json_object(raw or "") or "{}")
        body = parsed.get("prompt")
        if not isinstance(body, str) or not 1 <= len(body.strip()) <= MAX_PROMPT_CHARS or "\0" in body:
            raise ValueError
    except (AttributeError, ValueError) as exc:
        raise ValueError("invalid_blacklist_draft") from exc
    return {
        "prompt": body.strip(),
        "base_revision": payload["config_revision"],
        "source_count": len(rows),
        "sources": [
            {key: row[key] for key in ("candidate_id", "candidate_revision", "skill_name")}
            for row in rows
        ],
    }

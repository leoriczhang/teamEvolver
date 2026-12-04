"""Rewrite legacy experience as capabilities without changing its evidence."""
import asyncio

from team_skills.evolution.experience import REQUEST_FRAMING, experience_title
from team_skills.evolution.methodology import MethodologyOutputError, _ask
from team_skills.library.publication_policy import safe_experience_markdown
from teamEvolver.prompts.experience.maintenance import REWRITE


async def rewrite_experience(llm, notes, *, concurrency=8):
    """Batch unique inputs, retry rejected rows individually, and report failures."""
    inputs = dict(enumerate(sorted(set(notes))))
    gate = asyncio.Semaphore(concurrency)
    output, rejected = {}, {}

    async def review(ids, retry=True):
        try:
            async with gate:
                rows = await _ask(
                    llm, REWRITE, {"notes": [{"id": str(i), "markdown": inputs[i]} for i in ids]},
                    "notes", timeout_seconds=90,
                )
        except (TimeoutError, MethodologyOutputError, RuntimeError) as exc:
            rows = []
            reason = type(exc).__name__
        else:
            reason = "model output failed style or content checks"
        by_id = {}
        for row in rows:
            key = str(row.get("id"))
            by_id.setdefault(key, []).append(row.get("markdown"))
        missing = []
        for i in ids:
            values = by_id.get(str(i), [])
            body = values[0] if len(values) == 1 and isinstance(values[0], str) else ""
            if (experience_title(body) and not REQUEST_FRAMING.search(body)
                    and safe_experience_markdown(body) and len(body) >= len(inputs[i]) * 0.6
                    and body.count("\n") >= 2):
                output[inputs[i]] = body.strip() + "\n"
            else:
                missing.append(i)
        if missing and retry:
            await asyncio.gather(*(review([i], retry=False) for i in missing))
        else:
            rejected.update({inputs[i]: reason for i in missing})

    ids = list(inputs)
    await asyncio.gather(*(review(ids[start:start + 5]) for start in range(0, len(ids), 5)))
    return output, rejected

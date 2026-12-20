"""Worker handlers for Skill evolution, candidate validation and transfer."""

from __future__ import annotations

from team_skills.commands import load_command
from team_skills.evolution.candidate_pipeline import run_validation
from team_skills.evolution.cycle import run_cycle
from team_skills.evolution.experience.workflow import run_experience
from team_skills.evolution.model import model_for
from team_skills.evolution.repository import EvolutionRepository
from team_skills.prompt_studio import blacklist
from team_skills.prompt_studio.context import prompt_context
from team_skills.prompt_studio.runner import run_stage_test
from team_skills.reports.snapshot import OPERATION, run_snapshot
from team_skills.transfer.handler import transfer
from teamEvolver.prompts.skills.evolution import (
    MODEL_PROBE,
)
from teamEvolver.runtime import HandlerResult


async def evolve(task, services):
    command = await load_command(task, services)
    payload = command["payload"]
    if command["result"] is not None:
        return HandlerResult.succeed(task.task_id)
    with prompt_context(payload.get("config", {})):
        operation = payload.get("operation")
        if operation == "routing_dependencies":
            from team_skills.candidates.repository import CandidateRepository, CandidateStateError
            from team_skills.evolution import merge_dependencies as deps
            from team_skills.evolution.consolidation import finish
            try:
                return await deps.run(task, services, payload)
            except CandidateStateError as exc:
                result = {"status": "blocked", "job_id": task.task_id, "revision": payload["anchor"]["revision"],
                          "reason": str(exc)}
                async with services.tx.tenant_tx(task.tenant_id) as conn:
                    item = await CandidateRepository(services.tx).require(conn, payload["anchor"]["candidate_id"],
                                                                         for_update=True)
                    active = item["detail"].get("routing_merge", {}).get("dependencies") or {}
                    if active.get("job_id") == task.task_id:
                        await deps.report(conn, services.tx, item, result)
                    return await finish(conn, services, task, result)
        if operation == "routing_consolidation":
            from team_skills.candidates.repository import CandidateStateError
            from team_skills.evolution.consolidation import finish, run
            try:
                return await run(task, services, payload)
            except CandidateStateError as exc:
                async with services.tx.tenant_tx(task.tenant_id) as conn:
                    return await finish(conn, services, task, {"status": "blocked", "reason": str(exc)})
        if operation == "tracing_test":
            import os

            import httpx

            from teamEvolver.security import SecretBox, SecretRepository
            raw = payload["tracing"]
            key = services.extras["config"].langfuse_tracing_secret_key
            if raw.get("secret_ref"):
                master = os.environ.get("TEAMEVOLVER_SECRET_MASTER_KEY") or os.environ.get("TEAMEVOLVER_ROOT_API_KEY")
                async with services.tx.tenant_tx("default") as conn:
                    key = await SecretRepository(services.tx, SecretBox(master)).resolve(
                        conn, secret_ref=raw["secret_ref"])
            async with httpx.AsyncClient(timeout=15) as client:
                response = await client.get(raw["host"].rstrip("/") + "/api/public/projects",
                                            auth=(raw.get("public_key", ""), key))
            result = {"ok": response.is_success, "error": "" if response.is_success else "connection failed"}
            async with services.tx.tenant_tx(task.tenant_id) as conn:
                await services.tasks.require_current(conn, task)
                await EvolutionRepository(services.tx).finish(conn, task.task_id, result)
            return HandlerResult.succeed(task.task_id)
        if operation == "ov_bootstrap":
            import asyncio

            from teamEvolver.admin.openviking_dirs import ensure_openviking_dirs
            from teamEvolver.openviking.settings import effective as openviking_config

            config = await openviking_config(services, task.tenant_id)
            result = await asyncio.to_thread(ensure_openviking_dirs, config,
                                             account_id=payload["account"])
            async with services.tx.tenant_tx(task.tenant_id) as conn:
                await services.tasks.require_current(conn, task)
                await EvolutionRepository(services.tx).finish(conn, task.task_id, {"openviking_dirs": result})
            return HandlerResult.succeed(task.task_id)
        if operation in {"prompt_test", "model_test", blacklist.DRAFT_OPERATION}:
            model = (payload["config"].get("model", {}) if operation == blacklist.DRAFT_OPERATION
                     else payload.get("model"))
            llm = await model_for(services, task.tenant_id, model)
            if operation == "prompt_test":
                result = await run_stage_test(payload["stage_id"], payload["session"],
                                              system_prompt=payload["prompt"], llm_factory=lambda: llm)
            elif operation == blacklist.DRAFT_OPERATION:
                result = await blacklist.draft(llm, payload)
            else:
                import time
                started = time.monotonic()
                output = await llm.chat([{"role": "user", "content": MODEL_PROBE}], max_tokens=16)
                result = {"ok": True, "model": llm.model, "response": output,
                          "latency_ms": round((time.monotonic() - started) * 1000)}
            async with services.tx.tenant_tx(task.tenant_id) as conn:
                await services.tasks.require_current(conn, task)
                await EvolutionRepository(services.tx).finish(conn, task.task_id, result)
            return HandlerResult.succeed(task.task_id)
        return await run_cycle(task, services)


async def daily_report(task, services):
    command = await load_command(task, services, command_kind="skill.evolve")
    if command["payload"].get("operation") != OPERATION:
        return HandlerResult.fail("daily_report_replaced_by_schedule")
    if command["result"] is not None:
        return HandlerResult.succeed(task.task_id)
    return await run_snapshot(task, services, command["payload"])


def register_handlers():
    """Fixed code registry; the composition root injects live collaborators."""
    from team_skills.library.store import scoped_handler
    return {
        "skill.evolve": scoped_handler(evolve), "skill.validate": scoped_handler(run_validation),
        "skill.experience": scoped_handler(run_experience),
        "skill.daily_report": daily_report,
        "skill.transfer": scoped_handler(transfer),
    }

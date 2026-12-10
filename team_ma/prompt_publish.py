"""Publish a frozen Prompt candidate as a new version of its own entry Agent."""

from teamEvolver.managed_agents import MAError
from teamEvolver.runtime import HandlerResult

from .effects import Effects, UnknownEffect
from .prompt_context import agent_prompt
from .prompt_evolution import apply_prompt_edits
from .prompt_workspace import REVIEW_KIND
from .repository import MARepository
from .schemas import digest
from .synchronization import writable_agent

KIND = "ma.prompt_publish"


class PromptConflict(ValueError):
    pass


def _other_config(agent):
    return digest({k: v for k, v in writable_agent(agent).items() if k not in {"system", "version"}})


async def publish_version(client, effects, *, operation_id, proposal, intent):
    """Pin the reviewed baseline; reconcile an uncertain write without sending it twice."""
    ident, base_version, base_sha = (proposal[k] for k in ("agent_id", "base_version", "base_sha256"))
    candidate_sha = proposal["candidate_sha256"]
    expected_version = str(int(base_version) + 1)
    path = f"agents/{ident}"

    def verify(value):
        live = agent_prompt(ident, value)
        if (live and live["version"] == expected_version and live["sha256"] == candidate_sha
                and _other_config(value) == intent["config_sha256"]):
            return {"id": ident, "version": live["version"], "sha256": live["sha256"]}
        return None

    async def reconcile(_row):
        live = await client.request("GET", path)
        receipt = verify(live)
        if not receipt and str(live.get("version")) != base_version:
            raise PromptConflict("ma_prompt_publish_readback_conflict")
        return receipt

    async def send():
        current = await client.request("GET", path)
        base = agent_prompt(ident, current)
        if (not base or base["version"] != base_version or base["sha256"] != base_sha
                or _other_config(current) != intent["config_sha256"]):
            raise MAError(409, "PromptBaselineChanged")
        revised = (proposal["reviewed_system"] if "reviewed_system" in proposal
                   else apply_prompt_edits(base["system"], proposal["edits"]))
        if digest(revised) != candidate_sha:
            raise MAError(409, "PromptCandidateChanged")
        desired = {**writable_agent(current), "system": revised}
        written = await client.request("POST", path, json=desired)
        receipt = verify(written)
        if not receipt:
            receipt = await reconcile(None)
        if not receipt:
            raise UnknownEffect("MA response did not verify the Prompt version")
        return receipt

    receipt = await effects.apply(operation_id + ":agent", "agent-prompt-update", intent, send, reconcile)
    live = verify(await client.request("GET", path))
    if not live or live != receipt:
        raise PromptConflict("ma_prompt_publish_readback_conflict")
    return live


async def publish_prompt(task, services, client, connection, operation):
    repo = MARepository(services.tx)
    request = operation["input"]["request"]
    ident = connection["config"]["entry_agent_id"]
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        source = await repo.operation(conn, request["candidate_id"])
        current = await repo.connection(conn, task.subject_id)
    proposal = (source or {}).get("result") or {}
    if (not current or current["revision"] != connection["revision"] or not current["enabled"]
            or not source or source["kind"] not in {"ma.prompt", REVIEW_KIND}
            or source["connection_id"] != task.subject_id
            or proposal.get("status") != "candidate" or proposal.get("agent_id") != ident
            or proposal.get("candidate_sha256") != request["candidate_sha256"]):
        return HandlerResult.fail("ma_prompt_publish_candidate_changed")
    path = f"agents/{ident}"
    intent = operation["checkpoint"]
    audit = {
        "candidate_id": source["operation_id"], "agent_id": ident, "base_version": proposal["base_version"],
        "candidate_sha256": proposal["candidate_sha256"], "publisher": request["publisher"],
        "content_source": proposal.get("content_source", "te_evolution"), "validation_status": "not_run",
        **({"selected_changes": len(proposal["edits"])} if source["kind"] == REVIEW_KIND else {}),
    }

    async def finish(status, **data):
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            await services.tasks.require_current(conn, task)
            await repo.checkpoint(conn, task.task_id, intent, {**audit, **data, "status": status})

    try:
        if not intent:
            live = await client.request("GET", path)
            base = agent_prompt(ident, live)
            if (not base or base["version"] != proposal["base_version"]
                    or base["sha256"] != proposal["base_sha256"]):
                raise PromptConflict("ma_prompt_publish_baseline_changed")
            intent = {
                "agent_id": ident, "base_version": base["version"], "base_sha256": base["sha256"],
                "candidate_sha256": proposal["candidate_sha256"], "config_sha256": _other_config(live),
            }
            async with services.tx.tenant_tx(task.tenant_id) as conn:
                await services.tasks.require_current(conn, task)
                await repo.checkpoint(conn, task.task_id, intent)
        effects = Effects(services, task.tenant_id, task.subject_id, task.task_id, task=task)
        readback = await publish_version(client, effects, operation_id=task.task_id, proposal=proposal, intent=intent)
    except (PromptConflict, MAError) as exc:
        if isinstance(exc, MAError) and exc.status != 409:
            raise
        code = str(exc) if isinstance(exc, PromptConflict) else "ma_prompt_publish_baseline_changed"
        await finish("conflict", error_code=code)
        return HandlerResult.fail(code)
    await finish("published", published_version=readback["version"], prompt_sha256=readback["sha256"],
                 readback_verified=True)
    return HandlerResult.succeed(task.task_id)

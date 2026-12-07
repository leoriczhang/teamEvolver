"""Accept and read durable Skill commands shared by Worker entry points."""

from team_skills.evolution.repository import EvolutionRepository, digest


async def enqueue_command(conn, services, *, tenant_id, command_id, kind, request, payload, worker_kind=None):
    repo = EvolutionRepository(services.tx)
    command, created = await repo.accept(
        conn, tenant_id=tenant_id, command_id=command_id, kind=kind, request=request, payload=payload,
    )
    if created:
        await services.tasks.enqueue(
            conn, tenant_id=tenant_id, task_id=command_id, kind=worker_kind or kind, subject_type="skill_command",
            subject_id=command_id, schema_version="1", dedupe_key=command_id,
            payload_ref=command_id, payload_hash=command["payload_hash"],
            config_revision=int(command["payload"]["config_revision"]),
        )
    return command, created


async def load_command(task, services, *, command_kind=None) -> dict:
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        command = await EvolutionRepository(services.tx).command(conn, task.payload_ref)
    if not command or command["kind"] != (command_kind or task.kind):
        raise ValueError("skill command not found or wrong kind")
    if digest(command["payload"]) != task.payload_hash or command["payload_hash"] != task.payload_hash:
        raise ValueError("skill command payload hash mismatch")
    return command

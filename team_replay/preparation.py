"""One fenced, immutable preparation checkpoint shared by every Replay entry."""

from .artifacts import artifact_tree_sha256, skill_treatment_files, skill_treatment_members
from .repository import ReplayRepository


def skill_baseline_policy(baseline, candidate=None, *, versions=None, identities=None):
    """Carry actual base bytes (and known native identity) into MA preparation."""
    policies = {member["name"]: {} for member in skill_treatment_members(candidate)}
    for member in skill_treatment_members(baseline):
        name = member["name"]
        pin = policies.setdefault(name, {})
        pin["tree_sha256"] = artifact_tree_sha256(skill_treatment_files(member))
        version = (versions or {}).get(name)
        if isinstance(version, dict):
            version = version.get("revision")
        if type(version) is int or (isinstance(version, str) and version.isdecimal()):
            pin["version"] = int(version)
    for name, identity in (identities or {}).items():
        if name in policies and identity.get("skill_id"):
            policies[name]["skill_id"] = identity["skill_id"]
    return policies


async def prepare_cases(task, services, cases, skill_name="", records=None, *, skill_policy=None):
    hook = services.extras.get("ma_prepare_replay")
    if not hook:
        return None
    repo = ReplayRepository(services.tx)
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        saved = await repo.preparation(conn, task.tenant_id, task.task_id, task.payload_hash)
    if saved is not None:
        return saved
    options = {} if skill_policy is None else {"skill_policy": skill_policy}
    result = await hook(task, cases, skill_name, records=records or {}, **options)
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        return await repo.save_preparation(
            conn, tenant_id=task.tenant_id, run_id=task.task_id, input_hash=task.payload_hash, result=result,
        )

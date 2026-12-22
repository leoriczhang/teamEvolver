"""Short transactional Replay acceptance and immutable execution configuration."""
from __future__ import annotations

from dataclasses import replace

from .adapters.repository import ReplayAdapterRepository
from .config import load_replay_config, run_options
from .repository import ReplayRepository


async def enqueue(conn, services, *, tenant_id, domain, run_id, subject_id, request, spec=None,
                  dataset=None, options=None, operation="run", task_kind=None):
    repo = ReplayRepository(services.tx)
    config = await load_replay_config(services.extras["config_repo"], conn)
    if operation == "run":
        options = run_options(options or {}, defaults=config.config)
        if spec is not None:
            spec = replace(spec, limits=options)
    binding = await ReplayAdapterRepository(services.tx).binding(conn)
    if binding:
        binding = {key: binding[key] for key in ("adapter_id", "revision", "source_hash")}
    payload = {
        "operation": operation, "config": config.config, "config_revision": config.revision,
        "adapter": binding, "spec": spec.as_dict() if spec else None, "dataset": dataset,
        "options": options or {}, "domain": domain,
    }
    freeze = services.extras.get("ma_freeze_replay")
    if freeze and operation == "run":
        cases = list(spec.cases) if spec else (dataset or {}).get("execution_document", {}).get("cases", [])
        payload["ma_records"], payload["ma_errors"] = {}, {}
        for case in cases:
            try:
                payload["ma_records"].update(
                    await freeze(tenant_id, [case], subject_id if domain == "skill" else "", conn=conn))
            except ValueError as exc:
                payload["ma_errors"][case["case_id"]] = str(exc)
    record, created = await repo.accept(
        conn, tenant_id=tenant_id, domain=domain, run_id=run_id, subject_id=subject_id,
        request=request, payload=payload,
        dataset_id=dataset["document"]["dataset_id"] if dataset else "",
    )
    if created:
        await services.tasks.enqueue(
            conn, tenant_id=tenant_id, task_id=run_id,
            kind=task_kind or ("dataset.run" if domain == "dataset" else "replay.run"),
            subject_type=domain + "_replay", subject_id=subject_id, payload_ref=run_id,
            payload_hash=record["input_hash"], config_revision=config.revision,
            adapter_revision=binding["revision"] if binding else 0, dedupe_key=run_id,
        )
    return record

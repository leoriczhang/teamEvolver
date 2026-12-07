"""Worker-owned Dataset synthesis using frozen Session and Skill inputs."""
from __future__ import annotations

import asyncio
import hashlib

import httpx
from openai import APIError

from teamEvolver.managed_agents import MAError
from teamEvolver.runtime import HandlerResult

from .delivery_admission import admit_delivery_session
from .historical import HistoricalSourceExcluded, has_input_materials, historical_case
from .historical_inputs import freeze_first_images
from .repository import DatasetRepository
from .schema import make_document


async def synthesize(task, services, history, payload):
    factory = services.extras.get("replay_llm_factory")
    if factory is None:
        from team_skills.evolution.model import model_for
        llm = await model_for(services, task.tenant_id)
    else:
        llm = factory(payload["config"], task.tenant_id)
    fixed = payload["dataset"]
    automatic = fixed.get("trigger") == "automatic"
    sessions = [case["provenance"]["session_snapshot"] for case in fixed["document"]["cases"]]
    generated, invalid_checklists, unavailable, checklist_unavailable, excluded = [], 0, 0, 0, 0
    missing_attachments = 0
    for session in sessions:
        try:
            evidence = await admit_delivery_session(llm, session)
        except (ValueError, TimeoutError, RuntimeError, APIError):
            unavailable += 1
            continue
        if evidence is None:
            continue
        attachments = []
        if has_input_materials(session):
            attachments = freeze_first_images(session)
            recover = services.extras.get("dataset_recover_images")
            if not attachments and recover:
                try:
                    recovered = await recover(task.tenant_id, session)
                    attachments = freeze_first_images(session, recovered)
                except (ValueError, OSError, asyncio.TimeoutError, MAError, httpx.HTTPError):
                    pass
            if not attachments:
                missing_attachments += 1
                continue
        try:
            case = await historical_case(llm, session, fixed["skill_id"], materials=attachments)
        except HistoricalSourceExcluded:
            excluded += 1
            continue
        except ValueError:
            invalid_checklists += 1
            continue
        except (TimeoutError, RuntimeError, APIError):
            checklist_unavailable += 1
            continue
        case["provenance"]["delivery_admission"] = evidence
        generated.append(case)
    if not generated:
        if invalid_checklists:
            return HandlerResult.fail("dataset_original_checklist_invalid")
        if checklist_unavailable:
            if automatic:
                return HandlerResult.retry("dataset_final_delivery_synthesis_unavailable", backoff_seconds=120)
            return HandlerResult.fail("dataset_final_delivery_synthesis_unavailable")
        if unavailable:
            if automatic:
                return HandlerResult.retry("dataset_delivery_evidence_unavailable", backoff_seconds=120)
            return HandlerResult.fail("dataset_delivery_evidence_unavailable")
        if excluded:
            return HandlerResult.fail("dataset_requires_self_contained_text_session")
        if missing_attachments:
            return HandlerResult.fail("dataset_original_attachments_unavailable")
        return HandlerResult.fail("dataset_requires_three_real_delivery_rounds")
    sources = {
        case["provenance"]["session_id"]: case["provenance"] for case in fixed["document"]["cases"]
    }
    for case in generated:
        source_id = next(iter(case["provenance"].get("session_ids") or []), "")
        if source_id not in sources:
            return HandlerResult.fail("dataset_synthesis_source_unavailable")
        case["provenance"].update({
            key: value for key, value in sources[source_id].items()
            if key in {"session_id", "session_snapshot", "context_snapshot"}
            or (key == "source_runtime" and "input_recovery" not in case["provenance"])
        })
    repo = DatasetRepository(services.tx)
    saved = []
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        for index, case in enumerate(generated):
            dataset_id = "synth-" + hashlib.sha256(f"{task.task_id}:{index}".encode()).hexdigest()[:32]
            case["skill_ids"] = [fixed["skill_id"]]
            files = []
            for material in case["materials"]:
                if "content_b64" in material:
                    files.append({"path": material["path"], "sha256": material["sha256"],
                                  "size": material["size"], "content_b64": material.pop("content_b64")})
            document = make_document(
                dataset_id=dataset_id, name=str(case.get("metadata", {}).get("name") or dataset_id),
                description="基于真实会话自动合成。只验收最终产物和最终回复。"
                if automatic else "",
                skills=[{"skill_id": fixed["skill_id"], "revision": fixed.get("skill_revision")}],
                cases=[case], source={"kind": "original_session" if case["provenance"].get("baseline_mode")
                                      else "synthesized", "run_id": task.task_id,
                                      **({"trigger": "automatic"} if automatic else {})},
            )
            saved.append(await repo.save(conn, tenant_id=task.tenant_id, document=document, files=files))
        result = {"datasets": [{key: value for key, value in row.items() if key != "ingested_at"} for row in saved],
                  "count": len(saved), "source_session_count": len(fixed["document"]["cases"])}
        await history.finish(conn, "dataset", task.task_id, result)
    return HandlerResult.succeed(task.task_id)

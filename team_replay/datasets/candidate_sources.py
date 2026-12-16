"""Build a publish-evaluation Dataset from a Candidate's frozen source archives."""
from __future__ import annotations

import asyncio

import httpx
from openai import APIError

from session_ingestion.schemas import session_payload_hash
from teamEvolver.managed_agents import MAError
from teamEvolver.runtime import HandlerResult

from .delivery_admission import admit_delivery_session
from .historical import HistoricalSourceExcluded, has_input_materials, historical_case
from .historical_inputs import prepare_inputs
from .repository import DatasetNotFound, DatasetRepository, lock
from .schema import CANDIDATE_SOURCE, make_document
from .task_identity import unique_source_cases


async def generate_source_case(llm, services, tenant_id, candidate, ref):
    snapshot = await asyncio.to_thread(services.extras["session_payloads"].get_session, ref["content_ref"])
    if session_payload_hash(snapshot) != ref["content_hash"]:
        raise ValueError("Candidate Source archive changed")
    runtime, context = snapshot.get("runtime") or {}, snapshot.get("runtime_context") or {}
    if (runtime.get("type") != "managed-agents" or runtime.get("connection_id") != candidate["connection_id"]
            or not ref["native_session_id"] or context.get("source_session_id") != ref["native_session_id"]):
        raise ValueError("Candidate Source archive is outside the frozen MA scope")
    source = {**snapshot, "session_id": ref["session_id"]}
    delivery_evidence = await admit_delivery_session(llm, source)
    if not delivery_evidence:
        raise HistoricalSourceExcluded("three_real_deliveries_unverified")
    attachments = await prepare_inputs(services, tenant_id, source)
    if not attachments and has_input_materials(source):
        raise HistoricalSourceExcluded("original_attachments_unavailable")
    case = await historical_case(
        llm, source, candidate["skill_name"], materials=attachments,
        candidate_change={**ref["change"], "proposal": candidate.get("changes", {})},
        case_id="source-" + ref["session_id"],
    )
    case["provenance"].update(candidate_source=ref["change"], source_content_hash=ref["content_hash"],
                              delivery_admission=delivery_evidence)
    return case


async def synthesize_candidate_source(task, services, history, payload):
    fixed = payload["dataset"]
    candidate = fixed["candidate"]
    llm = None
    if fixed["sources"]:
        factory = services.extras.get("replay_llm_factory")
        if factory is None:
            from team_skills.evolution.model import model_for
            llm = await model_for(services, task.tenant_id)
        else:
            llm = factory(payload["config"], task.tenant_id)
    repo = DatasetRepository(services.tx)
    limit = asyncio.Semaphore(3)

    async def generate(ref):
        async with limit:
            try:
                return await generate_source_case(llm, services, task.tenant_id, candidate, ref), None
            except HistoricalSourceExcluded as exc:
                reason = str(exc)
            except (ValueError, FileNotFoundError):
                reason = "source_or_checklist_unverified"
            except (OSError, TimeoutError, RuntimeError, APIError, MAError, httpx.HTTPError):
                reason = "source_preparation_unavailable"
            return None, {"session_id": ref["session_id"], "native_session_id": ref["native_session_id"],
                          "reason": reason}

    generated = await asyncio.gather(*(generate(ref) for ref in fixed["sources"]))
    cases, duplicates = unique_source_cases(case for case, _ in generated if case)
    missing = [*fixed["missing"], *(error for _, error in generated if error)]
    files = {}
    for case in cases:
        for material in case["materials"]:
            # Dataset file ingestion is keyed by path across Cases.
            material.setdefault("original_path", material["path"])
            material["path"] = f"uploads/{case['case_id']}/{material['path'].removeprefix('uploads/')}"
            if "content_b64" in material:
                files[material["path"]] = {key: material[key] for key in ("path", "sha256", "size")}
                files[material["path"]]["content_b64"] = material.pop("content_b64")
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        await lock(conn, task.tenant_id, "dataset:" + task.task_id)
        try:
            saved = await repo.get(conn, task.task_id)
        except DatasetNotFound:
            document = make_document(
                dataset_id=task.task_id, name=f"{candidate['skill_name']} · 候选来源 r{candidate['revision']}"[:120],
                description=f"自动从此候选的实际改动来源生成。{len(cases)} 条可回放，"
                            f"{len(duplicates)} 条重复来源，{len(missing)} 条未覆盖。",
                cases=cases, skills=[candidate["skill_name"]], allow_empty=True,
                source={"kind": CANDIDATE_SOURCE, **{k: v for k, v in candidate.items() if k != "changes"},
                        "missing": missing, "duplicate_sources": duplicates},
                metadata={"read_only": True},
            )
            saved = await repo.save(conn, tenant_id=task.tenant_id, document=document, files=list(files.values()))
        await history.finish(conn, "dataset", task.task_id, {
            "dataset_id": task.task_id, "revision": saved["revision"], "case_count": saved["case_count"],
            "missing": saved["source"]["missing"],
        })
    return HandlerResult.succeed(task.task_id)

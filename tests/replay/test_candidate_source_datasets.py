"""Candidate-source generation and independent regression selection."""
import copy
import json
from types import SimpleNamespace

import pytest

from session_ingestion.queries import SessionQueries
from session_ingestion.schemas import session_payload_hash
from team_ma.repository import MARepository
from team_replay.datasets.candidate_selection import freeze_source_evaluation
from team_replay.datasets.candidate_sources import generate_source_case
from team_replay.datasets.historical import HistoricalSourceExcluded, historical_case
from team_replay.datasets.repository import DatasetRepository
from team_replay.datasets.schema import CANDIDATE_SOURCE, HISTORICAL_REGRESSION, make_document
from team_replay.handlers import register_handlers
from team_skills.candidates.repository import CandidateRepository
from team_skills.config import BundleLimits
from team_skills.evolution.repository import EvolutionRepository
from team_skills.evolution.source_datasets import (
    candidate_source_tick,
    change_sources,
    release_batch_preview,
    request_source_dataset,
    source_dataset_id,
)
from team_skills.handlers import register_handlers as register_skill_handlers
from team_skills.library.bundle import bundle_tree_sha256
from teamEvolver.config_runtime import ConfigRepository
from teamEvolver.runtime.services import build_services
from teamEvolver.runtime.worker import process_once
from tests.support.app import H, _login, _pod
from tests.support.postgres import _run
from tests.support.replay import bundle

QUERY = "用两段动画解释风扇降温的误解。"
QUOTE = "图示区分体感和室温"


def source():
    return {
        "session_id": "archived-task", "turns": [{"prompt_text": QUERY, "response_text": f"已交付，{QUOTE}。"}],
        "runtime": {"type": "managed-agents", "connection_id": "studio"},
        "runtime_context": {"source_session_id": "sesn-origin"},
    }


class Model:
    async def chat(self, messages, **options):
        prompt = json.loads(messages[1]["content"])
        assert "candidate_change" in prompt and prompt["turns"]["1"]["user"] == QUERY
        return json.dumps({
            "query": "This replacement must never be played",
            "request_sources": [{"turn": 1, "quote": QUERY}], "final_reply_turn": 1,
            "checks": [{"kind": "output", "text": "两类温度用图示分别表达", "role": "user",
                        "turn": 1, "quote": QUERY, "evidence_mode": "video", "coverage": "both",
                        "change_path": "references/experience/new.md"}],
        }, ensure_ascii=False)


def delivered_source():
    snapshot = source()
    snapshot["turns"] += [
        {"prompt_text": "区分蒸发和空气流动的作用", "response_text": "已交付带两种对照的修订成片。"},
        {"prompt_text": "结尾再加一段生活应用", "response_text": "已交付新增生活应用的成片。"},
    ]
    return snapshot


class DeliveryModel(Model):
    async def chat(self, messages, **options):
        if options.get("trace_name") == "replay.dataset_delivery_admission":
            turns = json.loads(messages[1]["content"])["turns"]
            return json.dumps({"real_task": True, "deliveries": [
                {"user_turn": row["turn"], "reply_turn": row["turn"], "quote": row["assistant"],
                 "result": row["assistant"]} for row in turns
            ]})
        return await super().chat(messages, **options)


@pytest.mark.asyncio
@pytest.mark.parametrize("snapshot", [source(), delivered_source()])
async def test_candidate_source_requires_real_deliveries_before_checklist_synthesis(snapshot):
    services = SimpleNamespace(extras={"session_payloads": SimpleNamespace(get_session=lambda _: snapshot)})
    ref = {
        "session_id": snapshot["session_id"], "native_session_id": "sesn-origin",
        "content_ref": "archive", "content_hash": session_payload_hash(snapshot),
        "change": {"notes": {"references/experience/new.md": [1]}},
    }
    candidate_scope = {"skill_name": "demo", "connection_id": "studio"}
    if len(snapshot["turns"]) < 3:
        with pytest.raises(HistoricalSourceExcluded, match="three_real_deliveries_unverified"):
            await generate_source_case(DeliveryModel(), services, "default", candidate_scope, ref)
        return
    case = await generate_source_case(DeliveryModel(), services, "default", candidate_scope, ref)
    assert case["provenance"]["delivery_admission"]["verified_rounds"] == 3
    assert case["provenance"]["source_content_hash"] == ref["content_hash"]


@pytest.mark.asyncio
async def test_candidate_source_iterates_one_real_request_and_does_not_use_the_model_query():
    case = await historical_case(Model(), source(), "demo",
                                 candidate_change={"notes": {"references/experience/new.md": [1]}})
    assert case["query"] == QUERY
    assert case["checks"][0]["text"] == "两类温度用图示分别表达"
    assert case["provenance"]["checklist_sources"]["H01"]["quote"] == QUERY
    assert case["checks"][0]["evidence_mode"] == "video"
    assert case["replay"]["progressive_disclosure"]["enabled"]


@pytest.mark.asyncio
async def test_attachment_reference_before_the_task_is_not_replayed_as_query():
    class AfterReference:
        async def chat(self, messages, **_):
            return json.dumps({
                "query": QUERY, "first_task_turn": 2, "final_reply_turn": 2,
                "request_sources": [{"turn": 2, "quote": QUERY}],
                "checks": [{"kind": "output", "text": "区分两种温度", "role": "user",
                            "turn": 2, "quote": QUERY, "evidence_mode": "video", "coverage": "both",
                            "change_path": "references/experience/new.md"}],
            })

    archived = source()
    archived["turns"].insert(0, {"prompt_text": "https://example.org/fan"})
    case = await historical_case(AfterReference(), archived, "demo",
                                 candidate_change={"notes": {"references/experience/new.md": [2]}})
    assert case["query"] == QUERY and case["provenance"]["turn_num"] == 2


def candidate():
    return {"candidate_id": "proposal", "revision": 3, "tree_sha256": "tree", "skill_name": "demo", "detail": {
        "session_ids": ["archived-task", "no-archive"],
        "baseline_identity": {"backend": "managed-agents", "connection_id": "studio"},
        "bundle_diff": {"after_tree_sha256": "tree", "files": [
            {"path": "references/experience/new.md", "status": "added"},
            {"path": "references/experience/old.md", "status": "unchanged"},
        ]},
        "experience_batch": {"sources": [
            {"path": "references/experience/new.md", "sources": [{"session_id": "archived-task", "turn": 1}]},
            {"path": "references/experience/old.md", "sources": [{"session_id": "unrelated", "turn": 1}]},
        ]},
    }}


def test_source_manifest_follows_exact_revision_and_excludes_unchanged_notes():
    item = candidate()
    refs = change_sources(item)
    assert set(refs) == {"archived-task", "no-archive"}
    assert refs["archived-task"]["notes"] == {"references/experience/new.md": [1]}
    assert source_dataset_id(item) != source_dataset_id({**item, "revision": 4})


@pytest.mark.postgres
def test_worker_builds_revision_scoped_dataset_and_freezes_only_real_independent_regression(
    pg_env, monkeypatch, tmp_path,
):
    snapshot = delivered_source()
    archives = {snapshot["session_id"]: snapshot}

    async def get_session(self, conn, *, session_id):
        archived = archives.get(session_id)
        if archived is None:
            return None
        return {"content_ref": "source-ref", "content_hash": session_payload_hash(archived),
                "meta": {"ma_connection_id": "studio",
                         "ma_parent_session_id": archived["runtime_context"]["source_session_id"]}}

    monkeypatch.setattr(SessionQueries, "get_session", get_session)
    services = build_services(role="worker", tx=pg_env.tx,
                              handlers={**register_handlers(), **register_skill_handlers()}, extras={
        "config_repo": ConfigRepository(pg_env.tx), "replay_llm_factory": lambda *_: DeliveryModel(),
        "session_payloads": SimpleNamespace(get_session=lambda ref: copy.deepcopy(snapshot)),
    })
    async def accept(conn):
        await MARepository(pg_env.tx).save(
            conn, tenant_id="default", connection_id="studio",
            config={"ma_base_url": "https://example.org/api/v3", "entry_agent_id": "agent-fixture"},
        )
        raw = candidate()
        raw["detail"].pop("baseline_identity")
        raw["detail"]["execution_provenance"] = [{"connection_id": "studio"}]
        files = bundle("demo")
        raw["detail"]["bundle_diff"]["after_tree_sha256"] = bundle_tree_sha256(files)
        return await CandidateRepository(pg_env.tx).create(
            conn, tenant_id="default", skill_name="demo", bundle=files, limits=BundleLimits(),
            detail=raw["detail"], candidate_id=raw["candidate_id"], proposed_action="create",
        )

    item = _run(pg_env, "default", accept)
    run_id = source_dataset_id(item)
    pg_env.tx.pool.run(candidate_source_tick(services, tenant_id="default"))

    async def verify_acceptance(conn):
        assert (await services.tasks.get(conn, task_id=run_id))["status"] == "queued"
        assert await request_source_dataset(conn, services, "default", item) == run_id

    _run(pg_env, "default", verify_acceptance)
    assert pg_env.tx.pool.run(process_once(services, owner_id="source-worker", kinds=["dataset.run"]))

    async def verify(conn):
        repo = DatasetRepository(pg_env.tx)
        document = await repo.get(conn, run_id)
        [case] = document["cases"]
        assert case["query"] == QUERY
        assert document["source"]["revision"] == item["revision"]
        assert document["source"]["missing"] == [{"session_id": "no-archive", "reason": "source_archive_unavailable"}]
        for data_id, kind, native, query in [
            ("same-origin", "manual_regression", "sesn-origin", "Different wording for same source"),
            ("old-source", "candidate_change_source", "sesn-old-source", "Old candidate"),
            ("regression", "manual_regression", "sesn-distinct", "Distinct archived job"),
        ]:
            sample = copy.deepcopy(case)
            sample["query"] = query
            sample["provenance"].update(session_id=data_id, native_session_id=native)
            if data_id == "regression":
                # Historical Dataset can be filed under a broader Skill and
                # its actual used-Skill list may be in the archived object.
                sample["skill_ids"] = ["studio"]
                sample["provenance"]["session_snapshot"].update(used_skills=["demo"], large="x" * 280_000)
                sample["provenance"]["session_snapshot"]["runtime_context"]["source_session_id"] = native
                task = sample["provenance"]["session_snapshot"]["turns"][0]
                task["prompt_text"] = query
                sample["provenance"]["request_sources"] = [{"turn": 1, "quote": query}]
                archives[data_id] = copy.deepcopy(sample["provenance"]["session_snapshot"])
            await repo.save(conn, tenant_id="default", document=make_document(
                dataset_id=data_id, name=data_id, cases=[sample], skills=sample["skill_ids"], source={"kind": kind},
            ))
        frozen = await freeze_source_evaluation(conn, pg_env.tx, dataset_id=run_id, candidate=item, seed="eval")
        assert [row["provenance"]["dataset_id"] for row in frozen["replay_cases"]] == [run_id, "regression"]
        assert all(row["provenance"]["baseline_mode"] == "controlled_ab" for row in frozen["replay_cases"])
        assert (await repo.get(conn, run_id))["cases"][0]["provenance"]["baseline_mode"] == "original_session"
        assert await repo.count(conn, purpose=CANDIDATE_SOURCE) == 2
        assert await repo.count(conn, purpose=HISTORICAL_REGRESSION) == 2
        assert await repo.recorded_dataset_sources(conn) == {"sesn-origin", "sesn-distinct"}
        plan = await release_batch_preview(conn, pg_env.tx, [item["candidate_id"]], connection_id="studio")
        assert plan["ready"]
        assert plan["source"][item["candidate_id"]]["dataset_id"] == run_id
        assert plan["regression"][item["candidate_id"]]["dataset_id"] == "regression"
        archived = archives["regression"].pop("large")
        unverified = await release_batch_preview(conn, pg_env.tx, [item["candidate_id"]], connection_id="studio")
        assert not unverified["ready"] and not unverified["regression"]
        archives["regression"]["large"] = archived

        source_document = (await repo.freeze(conn, run_id))["document"]
        await repo.save(conn, tenant_id="default", document=source_document, expected_revision=1)
        return frozen["replay_cases"], plan["plan_hash"], source_document

    expected, replaced_hash, source_document = _run(pg_env, "default", verify)
    with _pod(pg_env, tmp_path, monkeypatch, pod="release-batch") as client:
        _login(client, bootstrap=True)
        endpoint = "/api/skill-candidates/release-batch"
        cid = item["candidate_id"]
        headers = {**H, "X-MA-Connection-Id": "studio", "Idempotency-Key": "release-batch-test"}
        stale = client.post(endpoint, headers=headers, json={"candidate_ids": [cid], "plan_hash": replaced_hash})
        assert stale.status_code == 409, stale.text
        preview = client.get(endpoint, headers=headers, params={"candidate_id": cid}).json()
        request = {"candidate_ids": [cid], "plan_hash": preview["plan_hash"]}
        accepted = client.post(endpoint, headers=headers, json=request)
        assert accepted.status_code == 202, accepted.text
        task_id = accepted.json()["job_ids"][cid]
        assert client.post(endpoint, headers=headers, json=request).json() == accepted.json()

    async def advance_source_head(conn):
        await DatasetRepository(pg_env.tx).save(
            conn, tenant_id="default", document=source_document, expected_revision=2,
        )

    _run(pg_env, "default", advance_source_head)

    async def synthesize_again(*args, **kwargs):
        pytest.fail("A/B execution must not synthesize already verified Dataset cases again")

    async def execute(job, task, worker_services):
        actual = job["replay_cases"]
        assert [row["provenance"]["dataset_id"] for row in actual] == [run_id, "regression"]
        assert actual[0]["provenance"]["dataset_revision"] == 2
        assert [(row["query"], row["checks"], row["materials"]) for row in actual] == [
            (row["query"], row["checks"], row["materials"]) for row in expected
        ]
        assert all(row["provenance"]["baseline_mode"] == "controlled_ab" for row in actual)
        return {"verdict": "inconclusive", "validation_method": "full_ab"}

    monkeypatch.setattr("team_skills.evolution.model.model_for", synthesize_again)
    monkeypatch.setattr("team_skills.evolution.candidate_pipeline.evaluate_fixed_job", execute)
    assert pg_env.tx.pool.run(process_once(services, owner_id="ab-worker", kinds=["skill.validate"]))

    async def verify_execution(conn):
        command = await EvolutionRepository(pg_env.tx).command(conn, task_id)
        assert command["result"]["status"] == "evaluated"
        assert command["payload"]["release_plan_hash"]
        assert command["result"]["evaluation"]["replay"]["dataset_coverage"]["source_missing"] == []

    _run(pg_env, "default", verify_execution)

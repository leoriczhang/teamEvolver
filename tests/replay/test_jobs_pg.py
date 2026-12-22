"""Real PostgreSQL acceptance: replay snapshots, RLS, restart and Worker fencing."""

from __future__ import annotations

import base64
import os

import pytest

from team_replay.datasets.repository import DatasetConflict, DatasetRepository
from team_replay.handlers import register_handlers
from team_replay.repository import ReplayRepository
from teamEvolver.runtime.services import build_services
from teamEvolver.runtime.worker import process_once
from tests.support.app import H, _login, _pod
from tests.support.postgres import _run
from tests.support.replay import Host, bundle, document, judge

pytestmark = pytest.mark.skipif(
    not os.environ.get("TEAMEVOLVER_TEST_PG_DSN"), reason="TEAMEVOLVER_TEST_PG_DSN is not configured"
)


def save(env, *, empty=False, files=None):
    doc = document(empty=empty)
    if not empty:
        doc["skills"] = []
        doc["cases"][0]["skill_ids"] = []
    if files:
        doc["cases"][0]["materials"] = [{"path": "input.txt"}]
    return _run(
        env,
        "default",
        lambda conn: DatasetRepository(env.tx).save(
            conn,
            tenant_id="default",
            document=doc,
            files=files,
        ),
    )


def seed_skills(client):
    for name in ("demo", "helper"):
        response = client.post(
            "/api/skills",
            headers=H,
            json={
                "name": name,
                "description": "Use for work",
                "body": "Work",
            },
        )
        assert response.status_code == 200, response.text


def drive(env, host=None):
    services = build_services(
        role="worker",
        tx=env.tx,
        handlers=register_handlers(),
        extras={"replay_host_factory": lambda payload, tenant: host or Host(), "replay_judge": judge},
    )
    return env.tx.pool.run(process_once(services, owner_id="worker-a"))


@pytest.mark.postgres
def test_api_restart_worker_and_edit_do_not_change_replay_inputs(pg_env, tmp_path, monkeypatch):
    _run(
        pg_env,
        "default",
        lambda conn: DatasetRepository(pg_env.tx).save(
            conn,
            tenant_id="default",
            document=document(),
        ),
    )
    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        seed_skills(client)
        limits = {"concurrency": 2, "timeout_seconds": 45, "max_interactions": 3}
        settings = client.get("/api/replay/settings", headers=H).json()
        assert client.put("/api/replay/settings", headers=H, json={
            "expected_revision": settings["revision"], "config": limits,
        }).status_code == 200
        request = {
            "skill_id": "demo",
            "dataset_id": "ds-test",
            "candidate_skill_md": bundle("demo", "Better")["SKILL.md"].decode(),
            "candidate_files": {"scripts/run.py": "print('unsaved')"},
        }
        response = client.post("/api/replay-lab/runs", headers={**H, "Idempotency-Key": "once"}, json=request)
        assert response.status_code == 202, response.text
        rid = response.json()["run_id"]
        assert response.json()["skill_versions"] == {"demo": 1, "helper": 1}
        wrong = client.post("/api/replay-lab/runs", headers=H, json={**request, "expected_version": 2})
        assert wrong.status_code == 409, wrong.text
        wrong_hash = client.post("/api/replay-lab/runs", headers=H,
                                 json={**request, "expected_version": 1, "expected_tree_sha256": "wrong"})
        assert wrong_hash.status_code == 409, wrong_hash.text
    repo = DatasetRepository(pg_env.tx)
    changed = document()
    changed["cases"][0]["query"] = "Edited afterwards"
    _run(
        pg_env,
        "default",
        lambda conn: repo.save(
            conn,
            tenant_id="default",
            document=changed,
            expected_revision=1,
        ),
    )
    host = Host()
    drive(pg_env, host)
    with _pod(pg_env, tmp_path, monkeypatch, pod="b") as client:
        _login(client, bootstrap=False)
        row = client.get(f"/api/replay-lab/runs/{rid}", headers=H)
        assert row.status_code == 200, row.text
        assert row.json()["status"] == "succeeded" and row.json()["result"]["verdict"] == "accept"
        frozen = client.get(f"/api/replays/skill/{rid}/input", headers=H).json()
        assert frozen["spec"]["dataset"]["cases"][0]["query"] == "Execute the task"
        assert frozen["spec"]["limits"] == limits
        assert frozen["spec"]["metadata"]["skill_versions"] == {"demo": 1, "helper": 1}
        retry = client.post("/api/replay-lab/runs", headers={**H, "Idempotency-Key": "once"}, json=request)
        assert retry.status_code == 202 and retry.json()["run_id"] == rid
        from teamEvolver.storage.json_snapshots import JsonSnapshots

        async def no_hydration(*args, **kwargs):
            raise AssertionError("history must not hydrate full Session snapshots")

        async def cloud_unavailable(*args, **kwargs):
            raise AssertionError("historical reads must not require the live cloud")

        with monkeypatch.context() as patch:
            patch.setattr(JsonSnapshots, "hydrate", no_hydration)
            patch.setattr(client.app.state.services.extras["cloud_skill_provider"], "load", cloud_unavailable)
            history = client.get("/api/replay-lab/runs?skill_id=demo", headers=H)
            assert history.status_code == 200, history.text
            summary = history.json()["runs"][0]
            assert summary["skill_versions"] == {"demo": 1, "helper": 1}
            assert summary["result_summary"]["verdict"] == "accept"
            assert "input" not in summary and "result" not in summary and "cases" not in summary
    assert len(host.contexts) == 2
    assert host.contexts[1].treatment.skill["skills"][0]["bundle"]["files"][1]["path"] == "scripts/run.py"

@pytest.mark.postgres
def test_history_does_not_expand_large_legacy_inline_payloads(pg_env, monkeypatch):
    from teamEvolver.storage.json_snapshots import JsonSnapshots

    repo = ReplayRepository(pg_env.tx)

    async def run(conn):
        await repo.accept(
            conn, tenant_id="default", domain="skill", run_id="legacy", subject_id="demo", request={},
            payload={"inline": os.urandom(100_000).hex(), "spec": {"metadata": {"skill_versions": {"demo": 1}}}},
        )
        await repo.finish(conn, "skill", "legacy", {"verdict": "accept", "inline": os.urandom(100_000).hex()})

        async def no_hydration(*args, **kwargs):
            raise AssertionError("summary must not load old inline payloads")

        monkeypatch.setattr(JsonSnapshots, "hydrate", no_hydration)
        rows = await repo.summaries(conn, "skill", subject_id="demo")
        assert rows[0]["run_id"] == "legacy"
        assert rows[0]["skill_versions"] == {}
        assert rows[0]["result_summary"] is None
        assert "input" not in rows[0] and "result" not in rows[0]

    _run(pg_env, "default", run)


@pytest.mark.postgres
def test_dataset_revisions_materials_and_all_tables_are_tenant_isolated(pg_env):
    files = [{"path": "input.txt", "content_b64": base64.b64encode(b"original").decode()}]
    saved = save(pg_env, files=files)
    repo = DatasetRepository(pg_env.tx)
    fixed = _run(pg_env, "default", lambda conn: repo.freeze(conn, "ds-test"))
    assert fixed["document_hash"] == saved["document_hash"]
    material = fixed["execution_document"]["cases"][0]["materials"][0]
    assert base64.b64decode(material["content_b64"]) == b"original"
    with pytest.raises(DatasetConflict):
        _run(pg_env, "default", lambda conn: repo.save(conn, tenant_id="default", document=document()))
    for table in (
        "datasets",
        "dataset_revisions",
        "dataset_cases",
        "dataset_materials",
        "skill_replay_runs",
        "memory_replay_runs",
        "dataset_replay_runs",
    ):
        assert (
            _run(
                pg_env,
                "alpha",
                lambda conn, table=table: conn.fetchval(
                    f"SELECT count(*) FROM {pg_env.schema}.{table}",
                ),
            )
            == 0
        )
    with pytest.raises(Exception, match="row-level security"):
        _run(
            pg_env,
            "alpha",
            lambda conn: conn.execute(
                f"INSERT INTO {pg_env.schema}.dataset_materials(tenant_id,sha256,content,size) "
                "VALUES('default','forged',$1,1)",
                b"x",
            ),
        )


@pytest.mark.postgres
def test_empty_draft_and_worker_dataset_run(pg_env, tmp_path, monkeypatch):
    save(pg_env, empty=True)
    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        assert client.post("/api/datasets/ds-test/runs", headers=H, json={}).status_code == 400
        update = client.patch(
            "/api/datasets/ds-test",
            headers=H,
            json={
                "expected_revision": 1,
                "cases": document()["cases"],
            },
        )
        assert update.status_code == 200, update.text
        seed_skills(client)
        start = client.post("/api/datasets/ds-test/runs", headers=H, json={})
        assert start.status_code == 202, start.text
        assert start.json()["status"] == "queued"
        drive(pg_env)
        rid = start.json()["run_id"]
        result = client.get(f"/api/datasets/ds-test/runs/{rid}", headers=H).json()
        assert result["status"] == "succeeded" and result["completed"] == 1
        assert client.get(f"/api/datasets/ds-test/runs/{rid}/results/case-1", headers=H).json()["completed"]


@pytest.mark.postgres
def test_request_rolls_back_if_task_acceptance_fails(pg_env, tmp_path, monkeypatch):
    save(pg_env)
    from teamEvolver.runtime.repository import WorkerTaskRepository

    async def fail(*args, **kwargs):
        raise RuntimeError("enqueue failure")

    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        monkeypatch.setattr(WorkerTaskRepository, "enqueue", fail)
        response = client.post("/api/datasets/ds-test/runs", headers=H, json={})
        assert response.status_code == 500
    assert _run(pg_env, "default", lambda conn: ReplayRepository(pg_env.tx).list(conn, "dataset")) == []


CODE = """
from team_replay.hooks import AgentObservation
REPLAY_ADAPTER = {"enabled": True, "label": "fake"}
class Session:
    def __init__(self, context): self.context = context
    def send(self, message):
        return AgentObservation("fixed-v1", metrics={"tool_call_count": 1, "total_tokens":
            20 if self.context.treatment.branch == "baseline" else 10})
    def close(self): pass
class Factory:
    def open(self, context): return Session(context)
def build_replay_adapter(config): return Factory()
"""


@pytest.mark.postgres
def test_adapter_revision_is_fixed_and_source_requires_root(pg_env, tmp_path, monkeypatch):
    from team_replay.adapters.repository import ReplayAdapterRepository

    adapters = ReplayAdapterRepository(pg_env.tx)

    async def seed(conn):
        await adapters.save(conn, tenant_id="default", filename="example.py", source=CODE, expected_revision=None)
        await adapters.bind(conn, tenant_id="default", filename="example.py")

    _run(pg_env, "default", seed)
    save(pg_env)
    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        assert client.get("/api/replay-adapter/code?file=example.py", headers=H).status_code == 403
        response = client.post("/api/datasets/ds-test/runs", headers=H, json={})
        assert response.status_code == 202
        rid = response.json()["run_id"]
    _run(
        pg_env,
        "default",
        lambda conn: adapters.save(
            conn,
            tenant_id="default",
            filename="example.py",
            source=CODE.replace("fixed-v1", "changed-v2"),
            expected_revision=1,
        ),
    )
    services = build_services(role="worker", tx=pg_env.tx, handlers=register_handlers(), extras={"replay_judge": judge})
    pg_env.tx.pool.run(process_once(services, owner_id="a"))
    row = _run(pg_env, "default", lambda conn: ReplayRepository(pg_env.tx).get(conn, "dataset", rid))
    assert row["result"]["cases"]["case-1"]["final_response"] == "fixed-v1"
    assert row["input"]["adapter"]["revision"] == 1 and "source" not in row["input"]["adapter"]


@pytest.mark.postgres
def test_memory_runs_are_separate_and_inputs_survive_edits(pg_env, tmp_path, monkeypatch):
    request = {
        "subject_id": "facts",
        "dataset": document(),
        "runtime": {"type": "fake"},
        "baseline": {"revision": "v1", "uri": "viking://team/facts", "content": "Old"},
        "candidate": {"revision": "v2", "uri": "viking://team/facts", "content": "New"},
    }
    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        response = client.post("/api/replays/memory", headers=H, json=request)
        assert response.status_code == 202, response.text
        rid = response.json()["run_id"]
        drive(pg_env)
        result = client.get(f"/api/replays/memory/{rid}", headers=H).json()
        assert result["result"]["verdict"] == "accept"
        assert client.get(f"/api/replays/skill/{rid}", headers=H).status_code == 404


@pytest.mark.postgres
def test_worker_resume_keeps_completed_cases_and_cancel_prevents_new_work(pg_env, tmp_path, monkeypatch):
    from teamEvolver.runtime.repository import WorkerTaskRepository

    save(pg_env)
    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        response = client.post("/api/datasets/ds-test/runs", headers=H, json={})
        rid = response.json()["run_id"]
        original = ReplayRepository.finish

        async def fail_once(*args, **kwargs):
            raise RuntimeError("crash after Case checkpoint")

        monkeypatch.setattr(ReplayRepository, "finish", fail_once)
        host = Host()
        drive(pg_env, host)
        assert len(host.contexts) == 1
        monkeypatch.setattr(ReplayRepository, "finish", original)
        _run(
            pg_env,
            "default",
            lambda conn: conn.execute(
                f"UPDATE {pg_env.schema}.worker_tasks SET available_at=now() WHERE task_id=$1",
                rid,
            ),
        )
        drive(pg_env, host)
        assert len(host.contexts) == 1
        assert client.get(f"/api/datasets/ds-test/runs/{rid}", headers=H).json()["status"] == "succeeded"
        cancelled = client.post("/api/datasets/ds-test/runs", headers=H, json={}).json()["run_id"]
        client.post(f"/api/datasets/ds-test/runs/{cancelled}/cancel", headers=H)
        drive(pg_env, host)
        assert len(host.contexts) == 1
        status = _run(pg_env, "default", lambda conn: WorkerTaskRepository(pg_env.tx).get(conn, task_id=cancelled))
        assert status["status"] == "cancelled"


@pytest.mark.postgres
def test_two_workers_execute_each_case_once(pg_env, tmp_path, monkeypatch):
    import asyncio

    save(pg_env)
    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        response = client.post("/api/datasets/ds-test/runs", headers=H, json={})
        rid = response.json()["run_id"]
    host = Host()
    services = build_services(
        role="worker",
        tx=pg_env.tx,
        handlers=register_handlers(),
        extras={"replay_host_factory": lambda *_: host, "replay_judge": judge},
    )

    async def compete():
        return await asyncio.gather(process_once(services, owner_id="a"), process_once(services, owner_id="b"))

    claimed = pg_env.tx.pool.run(compete())
    assert sum(task is not None for task in claimed) == 1 and len(host.contexts) == 1
    result = _run(pg_env, "default", lambda conn: ReplayRepository(pg_env.tx).get(conn, "dataset", rid))
    assert result["result"]["completed"] == 1


@pytest.mark.postgres
def test_waiting_replay_uses_new_live_capacity_without_changing_frozen_options(pg_env, tmp_path, monkeypatch):
    import asyncio

    save(pg_env)
    with _pod(pg_env, tmp_path, monkeypatch, pod="capacity") as client:
        _login(client, bootstrap=True)
        client.put("/api/replay/settings", headers=H, json={"expected_revision": 1, "config": {"concurrency": 1}})
        rid = client.post("/api/datasets/ds-test/runs", headers=H, json={}).json()["run_id"]
    host = Host()
    services = build_services(role="worker", tx=pg_env.tx, handlers=register_handlers(),
                              extras={"replay_host_factory": lambda *_: host, "replay_judge": judge})
    from teamEvolver.runtime import HandlerResult

    async def adapter_check(task, services):
        return HandlerResult.succeed()

    async def run():
        from teamEvolver.config_runtime import ConfigRepository

        async with pg_env.tx.tenant_tx("default") as conn:
            configs = ConfigRepository(pg_env.tx)
            runtime = await configs.read_tenant_module(conn, "runtime")
            await configs.write_tenant_module(
                conn, module="runtime", expected_revision=runtime.revision,
                config={**runtime.config, "replay_concurrency": 3},
            )
            occupied = {}
            for index in range(3):
                key = f"replay:slot:{index}"
                occupied[key] = await services.leases.acquire(
                    conn, tenant_id="default", resource_key=key, owner_id="other", lease_seconds=60,
                )
                assert occupied[key] is not None
        await asyncio.wait_for(process_once(services, owner_id="waiting"), timeout=1)
        assert not host.contexts
        # One Worker can process independent work while this replay is parked.
        other = build_services(role="worker", tx=pg_env.tx, handlers={"replay.run": adapter_check})
        async with pg_env.tx.tenant_tx("default") as conn:
            await other.tasks.enqueue(conn, tenant_id="default", task_id="ready-peer", kind="replay.run")
        claimed = await process_once(other, owner_id="waiting")
        assert claimed and claimed.task_id == "ready-peer"
        async with pg_env.tx.tenant_tx("default") as conn:
            task = await services.tasks.get(conn, task_id=rid)
            assert (task["status"], task["attempt"], task["error_code"]) == (
                "retry_wait", 0, "replay_capacity_unavailable",
            )
            runtime = await configs.read_tenant_module(conn, "runtime")
            await configs.write_tenant_module(
                conn, module="runtime", expected_revision=runtime.revision,
                config={**runtime.config, "replay_concurrency": 4},
            )
            await conn.execute(f"UPDATE {pg_env.schema}.worker_tasks SET available_at=now() WHERE task_id=$1", rid)
        await process_once(services, owner_id="replacement")
        async with pg_env.tx.tenant_tx("default") as conn:
            # All three leases remained occupied, so the waiting job could only use slot four.
            for key, fence in occupied.items():
                assert await services.leases.release(conn, tenant_id="default", resource_key=key,
                                                    owner_id="other", fence=fence)
            record = await ReplayRepository(pg_env.tx).get(conn, "dataset", rid)
            assert record["input"]["config"]["concurrency"] == 1
            assert record["input"]["options"]["concurrency"] == 1
    pg_env.tx.pool.run(run())
    row = _run(pg_env, "default", lambda conn: services.tasks.get(conn, task_id=rid))
    assert row["status"] == "succeeded" and row["attempt"] == 1


@pytest.mark.postgres
def test_current_engine_integrates_with_candidate_validation(pg_env, tmp_path, monkeypatch):
    from team_skills.handlers import register_handlers as skill_handlers
    from tests.support.candidates import candidate, seed_candidate

    cid = seed_candidate(pg_env)
    _run(
        pg_env,
        "default",
        lambda conn: conn.execute(
            f"UPDATE {pg_env.schema}.skill_candidates SET detail=$1::jsonb WHERE candidate_id=$2",
            __import__("json").dumps({"replay_cases": [{**document()["cases"][0], "skill_ids": ["demo"]}]}),
            cid,
        ),
    )
    host = Host()
    services = build_services(
        role="worker",
        tx=pg_env.tx,
        handlers=skill_handlers(),
        extras={"replay_host_factory": lambda *_: host, "replay_judge": judge},
    )
    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        _login(client, bootstrap=True)
        response = client.post(f"/api/skill-candidates/{cid}/evaluate", headers=H,
                               json={"validation_method": "full_ab"})
        assert response.status_code == 202
        pg_env.tx.pool.run(process_once(services, owner_id="candidate"))
    row = candidate(pg_env, cid)
    assert row["verdict"] == "accept" and len(host.contexts) == 2
    history = _run(
        pg_env,
        "default",
        lambda conn: ReplayRepository(pg_env.tx).get(
            conn,
            "skill",
            response.json()["job_id"],
        ),
    )
    assert history["result"]["replay"]["verdict"] == "accept"


@pytest.mark.postgres
def test_candidate_resume_retains_each_completed_case(pg_env, tmp_path, monkeypatch):
    import copy
    import json

    from team_replay.queries import present_run
    from team_skills.handlers import register_handlers as skill_handlers
    from tests.support.candidates import candidate, seed_candidate

    cid = seed_candidate(pg_env)
    cases = []
    for index in range(3):
        case = copy.deepcopy(document()["cases"][0])
        case.update(case_id=f"case-{index}", skill_ids=["demo"])
        cases.append(case)
    _run(
        pg_env, "default",
        lambda conn: conn.execute(
            f"UPDATE {pg_env.schema}.skill_candidates SET detail=$1::jsonb WHERE candidate_id=$2",
            json.dumps({"replay_cases": cases}), cid,
        ),
    )
    host = Host()
    services = build_services(
        role="worker", tx=pg_env.tx, handlers=skill_handlers(),
        extras={"replay_host_factory": lambda *_: host, "replay_judge": judge},
    )
    original = ReplayRepository.finish

    async def fail_after_checkpoints(*args, **kwargs):
        raise RuntimeError("crash after checkpointing all Cases")

    with _pod(pg_env, tmp_path, monkeypatch, pod="candidate-resume") as client:
        _login(client, bootstrap=True)
        accepted = client.post(f"/api/skill-candidates/{cid}/evaluate", headers=H,
                               json={"validation_method": "full_ab"}).json()
        monkeypatch.setattr(ReplayRepository, "finish", fail_after_checkpoints)
        pg_env.tx.pool.run(process_once(services, owner_id="first"))
        assert len(host.contexts) == 6

        async def progress(conn):
            record = await ReplayRepository(pg_env.tx).get(conn, "skill", accepted["job_id"])
            return await present_run(conn, services, "skill", record)

        view = _run(pg_env, "default", progress)
        assert view["completed"] == 3 and view["succeeded"] == 3
        assert len(view["cases"]) == 3 and view["result"] is None
        monkeypatch.setattr(ReplayRepository, "finish", original)
        _run(
            pg_env, "default", lambda conn: conn.execute(
                f"UPDATE {pg_env.schema}.worker_tasks SET available_at=now() WHERE task_id=$1",
                accepted["job_id"],
            ),
        )
        pg_env.tx.pool.run(process_once(services, owner_id="resumed"))
        assert len(host.contexts) == 6
        assert candidate(pg_env, cid)["verdict"] == "accept"


@pytest.mark.postgres
@pytest.mark.parametrize(("mode", "images"), [
    ("manual", "none"), ("manual", "first"), ("manual", "later"), ("manual", "corrupt"),
    ("automatic", "none"), ("automatic", "first"),
])
def test_session_selection_and_async_synthesis_use_persisted_inputs(pg_env, tmp_path, monkeypatch, mode, images):
    import hashlib
    import io
    import json
    import zipfile

    from session_ingestion.schemas import session_payload_hash
    from team_replay.datasets.schedule import dataset_synthesis_tick
    from teamEvolver.config_runtime import ConfigRepository

    session = {
        "session_id": "s1",
        "runtime": {"type": "fake"},
        "used_skills": ["demo"],
        "turns": [{"turn_num": i, "prompt_text": f"Work request {i}", "response_text": f"Delivered version {i}"}
                  for i in range(1, 4)],
    }
    jpeg = b"\xff\xd8\xff" + b"original input bytes" + b"\xff\xd9"
    digest = hashlib.sha256(jpeg).hexdigest()
    image_path = "uploads/img_v3_original.jpg"
    if images != "none":
        session["turns"][1 if images == "later" else 0]["prompt_text"] += "\n![image](img_v3_original)"
        session["runtime"]["materials_missing"] = [{"file_id": "file-original", "resource_type": "file"}]

    async def recover(tenant, source):
        assert tenant == "default" and source["session_id"] == "s1"
        return [{"path": image_path, "original_file_id": "file-original", "source_turn": 1,
                 "media_type": "image/jpeg", "size": len(jpeg), "sha256": digest,
                 "content_b64": base64.b64encode(jpeg if images != "corrupt" else jpeg[::-1]).decode()}]

    async def seed(conn):
        await conn.execute(
            f"INSERT INTO {pg_env.schema}.sessions"
            "(tenant_id,session_id,content_ref,content_hash,source,business_time,meta) "
            """VALUES('default','s1','s1',$1,'fake',now(),'{"num_turns":3,"used_skills":["demo"]}')""",
            session_payload_hash(session),
        )

    _run(pg_env, "default", seed)

    class Payloads:
        def get_session(self, ref):
            return session

    class Model:
        async def chat(self, *args, **kwargs):
            if kwargs.get("trace_name") == "replay.historical_checklist_separation":
                return json.dumps({"leaked_check_ids": []})
            if kwargs.get("trace_name") == "replay.dataset_delivery_admission":
                return json.dumps({"real_task": True, "deliveries": [
                    {"user_turn": i, "reply_turn": i, "quote": f"Delivered version {i}", "result": f"Version {i}"}
                    for i in range(1, 4)
                ]})
            return json.dumps({
                "query": "Complete the work using the third revision.",
                "first_task_turn": 1,
                "request_sources": [{"turn": 1, "quote": "Work request 1"},
                                    {"turn": 3, "quote": "Work request 3"}], "final_reply_turn": 3,
                "checks": [{"kind": "output", "text": "Deliver version 3.", "turn": 3, "evidence_mode": "text",
                            "role": "assistant", "quote": "Delivered version 3"}],
            })

    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as client:
        client.app.state.services.extras["session_payloads"] = Payloads()
        _login(client, bootstrap=True)
        seed_skills(client)
        config_repo = ConfigRepository(pg_env.tx)
        services = build_services(
            role="worker", tx=pg_env.tx, handlers=register_handlers(),
            extras={"replay_llm_factory": lambda *_: Model(), "dataset_recover_images": recover,
                    "config_repo": config_repo, "session_payloads": Payloads()},
        )
        if mode == "automatic":
            def tick():
                return pg_env.tx.pool.run(dataset_synthesis_tick(services, tenant_id="default"))

            assert tick() == {"state": "disabled"}

            async def enable(conn):
                config = await config_repo.read_tenant_module(conn, "replay")
                await config_repo.write_tenant_module(
                    conn, module="replay", expected_revision=config.revision,
                    config={"dataset_synthesis_automatic": True, "dataset_synthesis_skill": "demo"},
                )

            _run(pg_env, "default", enable)
            scheduled = tick()
            assert scheduled["state"] == "enqueued"
            rid = scheduled["job_id"]
            assert tick() == {"state": "active"}
        else:
            selected = client.post("/api/datasets", headers=H, json={"name": "selected", "session_ids": ["s1"]})
            assert selected.status_code == 201, selected.text
            response = client.post(
                "/api/replay-lab/datasets/synthesize", headers=H, json={"skill_id": "demo", "session_ids": ["s1"]}
            )
            assert response.status_code == 202, response.text
            rid = response.json()["job_id"]
        pg_env.tx.pool.run(process_once(services, owner_id="synthesis"))
        if images in {"later", "corrupt"}:
            error = _run(pg_env, "default", lambda conn: conn.fetchval(
                f"SELECT error_code FROM {pg_env.schema}.worker_tasks WHERE task_id=$1", rid))
            assert error == ("dataset_material_arrived_after_task" if images == "later"
                             else "dataset_original_attachments_unavailable")
            return
        result = client.get(f"/api/replay-lab/jobs/{rid}/result", headers=H).json()["result"]
        assert result["count"] == 1
        case = result["datasets"][0]["cases"][0]
        assert case["provenance"]["evaluation_scope"] == "final_delivery"
        if images == "first":
            assert case["query"] == "Work request 1"
            assert case["provenance"]["source_runtime"]["materials_missing"] == []
            assert "content_b64" not in case["materials"][0]
            did = result["datasets"][0]["dataset_id"]
            exported = client.get(f"/api/datasets/{did}/export", headers=H)
            assert exported.status_code == 200, exported.text
            with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
                out = json.loads(archive.read("dataset.json"))["cases"][0]["materials"][0]
            assert out["path"] == image_path and out["sha256"] == digest
            assert base64.b64decode(out["content_b64"]) == jpeg
        else:
            assert case["provenance"]["source_runtime"] == {"type": "fake"}
            assert case["query"] == "Complete the work using the third revision."
        assert case["replay"]["progressive_disclosure"]["enabled"] is True
        if mode == "automatic":
            saved = result["datasets"][0]
            assert saved["source"]["trigger"] == "automatic"
            listed = client.get("/api/datasets", headers=H).json()["datasets"]
            assert [entry["dataset_id"] for entry in listed] == [saved["dataset_id"]]
            assert client.delete(f"/api/datasets/{saved['dataset_id']}", headers=H).status_code == 200

            async def simulate_new_archive(conn):
                await conn.execute(
                    f"UPDATE {pg_env.schema}.worker_tasks SET created_at=now()-interval '6 minutes' WHERE task_id=$1",
                    rid,
                )
                await conn.execute(f"UPDATE {pg_env.schema}.sessions SET content_hash='new-hash' WHERE session_id='s1'")

            _run(pg_env, "default", simulate_new_archive)
            assert tick() == {"state": "no_new_sources"}


@pytest.mark.postgres
def test_root_adapter_source_test_is_async_and_never_runs_on_api(pg_env):
    from fastapi.testclient import TestClient

    from teamEvolver.app import create_app
    from teamEvolver.config_runtime import ConfigRepository
    from teamEvolver.tenants.registry import TenantContext

    async def authorizer(request, services):
        request.state.tenant = TenantContext("default", "default")
        request.state.console_user = {"service_root": request.headers.get("x-root") == "yes"}
        request.state.service_root_authenticated = request.headers.get("x-root") == "yes"

    services = build_services(role="api", tx=pg_env.tx, extras={"config_repo": ConfigRepository(pg_env.tx)})
    client = TestClient(create_app(services=services, authorizer=authorizer))
    test = {"file": "example.py", "code": CODE, "query": "hello", "context": {"runtime_type": "fake"}}
    assert client.post("/api/replay-adapter/code/test", json=test).status_code == 403
    response = client.post("/api/replay-adapter/code/test", headers={"x-root": "yes"}, json=test)
    assert response.status_code == 202, response.text
    rid = response.json()["run_id"]
    record = _run(pg_env, "default", lambda conn: ReplayRepository(pg_env.tx).get(conn, "skill", rid))
    assert record["result"] is None
    assert "code" not in str(record["input"])
    worker = build_services(role="worker", tx=pg_env.tx, handlers=register_handlers())
    pg_env.tx.pool.run(process_once(worker, owner_id="root-test"))
    result = _run(pg_env, "default", lambda conn: ReplayRepository(pg_env.tx).get(conn, "skill", rid))
    assert result["result"]["observation"]["response"] == "fixed-v1"


@pytest.mark.postgres
def test_cancelled_candidate_replay_does_not_open_another_case_or_publish(pg_env, tmp_path, monkeypatch):
    import copy
    import json
    import threading

    from team_skills.handlers import register_handlers as skill_handlers
    from teamEvolver.config_runtime import ConfigRepository
    from teamEvolver.observability.task_logs import TaskLogBuffer, TaskLogRepository
    from teamEvolver.runtime import WorkerTaskRepository
    from tests.support.candidates import candidate, seed_candidate

    cid = seed_candidate(pg_env)
    cases = []
    for index in range(3):
        case = copy.deepcopy(document()["cases"][0])
        case.update(case_id=f"case-{index}", skill_ids=["demo"])
        cases.append(case)
    _run(pg_env, "default", lambda conn: conn.execute(
        f"UPDATE {pg_env.schema}.skill_candidates SET detail=$1::jsonb WHERE candidate_id=$2",
        json.dumps({"replay_cases": cases}), cid,
    ))
    own_tasks, logs = WorkerTaskRepository(pg_env.tx), TaskLogRepository(pg_env.tx)
    writer = TaskLogBuffer(logs)
    host, cancelled = Host(), threading.Event()

    def cancel_after_first_answer(**kwargs):
        if not cancelled.is_set():
            _run(pg_env, "default", lambda conn: own_tasks.request_cancel(conn, task_id=run_id))
            cancelled.set()
        return judge(**kwargs)

    async def configure(conn):
        configs = ConfigRepository(pg_env.tx)
        replay = await configs.read_tenant_module(conn, "replay")
        await configs.write_tenant_module(conn, module="replay", expected_revision=replay.revision,
                                          config={**replay.config, "concurrency": 1})

    _run(pg_env, "default", configure)
    with _pod(pg_env, tmp_path, monkeypatch, pod="candidate-cancel") as client:
        _login(client, bootstrap=True)
        response = client.post(f"/api/skill-candidates/{cid}/evaluate", headers=H,
                               json={"validation_method": "full_ab"})
        assert response.status_code == 202, response.text
        run_id = response.json()["job_id"]
    services = build_services(role="worker", tx=pg_env.tx, handlers=skill_handlers(), extras={
        "replay_host_factory": lambda *_: host, "replay_judge": cancel_after_first_answer, "task_log_buffer": writer,
    })

    async def run():
        writer.start()
        try:
            await process_once(services, owner_id="worker", task_ids=[run_id])
        finally:
            await writer.close()

    pg_env.tx.pool.run(run())
    row = _run(pg_env, "default", lambda conn: own_tasks.get(conn, task_id=run_id))
    assert cancelled.is_set() and row["status"] == "cancelled" and row["error_code"] == ""
    assert len(host.contexts) == 2 and set(host.closed) == {ctx.request_id for ctx in host.contexts}
    assert _run(pg_env, "default", lambda conn: ReplayRepository(pg_env.tx).cases(conn, "skill", run_id)) == {}
    assert candidate(pg_env, cid)["status"] != "published"
    recorded = pg_env.tx.pool.run(logs.page("default", task_id=run_id, level=None, days=1, before_id=None, limit=10))
    assert recorded["items"][0]["details"]["status"] == "cancelled"
    assert all(event["level"] != "error" for event in recorded["items"])


@pytest.mark.postgres
def test_concurrent_cases_renew_one_replay_lease_instead_of_polling_each_case(pg_env, tmp_path, monkeypatch):
    import asyncio
    import copy
    import threading

    from teamEvolver.runtime.repository import ResourceLeaseRepository

    value = document()
    source = value["cases"][0]
    value["cases"] = [{**copy.deepcopy(source), "case_id": f"case-{i}", "skill_ids": []} for i in range(4)]
    value["skills"] = []
    _run(pg_env, "default", lambda conn: DatasetRepository(pg_env.tx).save(
        conn, tenant_id="default", document=value,
    ))
    with _pod(pg_env, tmp_path, monkeypatch, pod="heartbeat-scaling") as client:
        _login(client, bootstrap=True)
        response = client.post("/api/datasets/ds-test/runs", headers=H, json={})
        assert response.status_code == 202, response.text
    all_inside, release = threading.Event(), threading.Event()
    count = 0
    lock = threading.Lock()
    pulses = []

    def delayed_judge(**kwargs):
        nonlocal count
        with lock:
            count += 1
            if count == 4:
                all_inside.set()
        assert release.wait(timeout=5)
        return judge(**kwargs)

    original = ResourceLeaseRepository.heartbeat

    async def record_pulse(self, conn, **values):
        if values["resource_key"].startswith("replay:"):
            pulses.append(values["resource_key"])
        return await original(self, conn, **values)

    monkeypatch.setattr(ResourceLeaseRepository, "heartbeat", record_pulse)
    services = build_services(role="worker", tx=pg_env.tx, handlers=register_handlers(), extras={
        "replay_host_factory": lambda *_: Host(), "replay_judge": delayed_judge,
    })

    async def run():
        processing = asyncio.create_task(process_once(services, owner_id="heartbeat-worker"))
        try:
            assert await asyncio.to_thread(all_inside.wait, 3)
            await asyncio.sleep(0.4)  # Old implementation renews the same lease once per Case before this.
        finally:
            release.set()
            await asyncio.wait_for(processing, timeout=5)

    pg_env.tx.pool.run(run())
    assert count == 4 and pulses == []

"""CAS identity, historical image conversion, tenant isolation and real reads."""
import base64
import copy
import gzip
import hashlib
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from team_ma.replay_support import capabilities
from team_replay._util import stable_hash
from team_replay.api.runs import create_router
from team_replay.engine import make_context
from team_replay.evidence import artifact_evidence
from team_replay.execution import run_branch
from team_replay.hooks import AgentObservation
from team_replay.repository import ReplayRepository
from team_replay.visual_prompt import judge_content
from teamEvolver.storage.artifacts import ArtifactStore, deduplicate_artifacts, reference
from teamEvolver.storage.postgres import PostgresObjectStore
from teamEvolver.tenants.registry import TenantContext, reset_current_tenant, set_current_tenant
from tests.support.postgres import _run

# Real decodable 1x1 PNG.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="
)


@pytest.mark.postgres
def test_content_identity_crosses_owners_but_not_tenants(pg_env):
    save = capabilities(SimpleNamespace(tx=pg_env.tx), "alpha")["save_artifact"]
    first = pg_env.tx.pool.run(save("hero.png", PNG, "baseline"))
    again = pg_env.tx.pool.run(save("poster.png", PNG, "candidate"))
    assert first["object_ref"] == again["object_ref"]
    assert (first["path"], again["path"]) == ("hero.png", "poster.png")
    assert first["owner_id"] != again["owner_id"]
    assert _run(pg_env, "alpha", lambda c: c.fetchval(
        f"SELECT count(*) FROM {pg_env.schema}.storage_objects WHERE tenant_id='alpha'",
    )) == 1
    assert _run(pg_env, "alpha", lambda c: ArtifactStore(pg_env.tx, "alpha").load(c, first)) == PNG
    with pytest.raises(FileNotFoundError):
        _run(pg_env, "beta", lambda c: ArtifactStore(pg_env.tx, "beta").load(c, first))
    model = b"glTF\x02\x00\x00\x00" + bytes(range(256))
    ref = _run(pg_env, "alpha", lambda c: ArtifactStore(pg_env.tx, "alpha").save(c, "mesh.glb", model))
    assert ref["mime_type"] == "model/gltf-binary"
    assert _run(pg_env, "alpha", lambda c: ArtifactStore(pg_env.tx, "alpha").load(c, ref)) == model
    assert artifact_evidence("mesh.glb", model)["visual_verification"] == "unavailable"


def test_duplicate_rounds_keep_aliases_sources_and_changed_versions():
    sha = hashlib.sha256(PNG).hexdigest()
    old = {"path": "hero.png", "sha256": sha, "size": len(PNG), "round": 1, "source_file_id": "file1"}
    alias = {**old, "path": "poster.png", "round": 2, "source_file_id": "file2"}
    version = {**old, "sha256": "f" * 64, "round": 3}
    items = [old, alias, old, version]
    before = copy.deepcopy(items)
    actual = deduplicate_artifacts(items)
    assert items == before and len(actual) == 2
    assert {item["path"] for item in actual[0]["occurrences"]} == {"hero.png", "poster.png"}
    assert {item["round"] for item in actual[0]["occurrences"]} == {1, 2}
    assert deduplicate_artifacts(actual) == actual


def test_branch_merges_repeated_outputs_across_actual_interactions():
    class Session:
        turn = 0

        def send(self, message):
            self.turn += 1
            return AgentObservation("answer", artifacts=({
                "path": "hero.png", "sha256": hashlib.sha256(PNG).hexdigest(),
                "size": len(PNG), "round": self.turn,
            },))

        def close(self):
            pass

    session = Session()
    context = make_context("candidate", None, {}, {"runtime": {"type": "fake"}}, 0)

    def judge(**kwargs):
        return {"judge": "model", "all_satisfied": session.turn == 3,
                "items": [{"id": "R1", "satisfied": session.turn == 3, "evidence": "observed"}]}

    result = run_branch(
        None, context, {"query": "draw", "checks": [{"id": "R1", "text": "create picture", "kind": "output"}]},
        harness={}, max_interactions=3, session=session, judge=judge, feedback=lambda **kwargs: "continue",
    )
    assert result["completed"] and result["interaction_turns"] == 3
    assert len(result["artifacts"]) == 1
    assert {item["round"] for item in result["artifacts"][0]["occurrences"]} == {1, 2, 3}


def test_visual_request_caps_and_omissions_are_explicit(monkeypatch):
    monkeypatch.setattr("team_replay.visual_prompt.thumbnail", lambda raw: raw)
    monkeypatch.setattr("team_replay.visual_prompt.MAX_TOTAL_BYTES", 15)
    data = [bytes([n]) * 6 for n in range(5)]
    refs = [{"sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw)} for raw in data]
    objects = {ref["sha256"]: raw for ref, raw in zip(refs, data)}
    content = judge_content({"evidence": {"image_refs": refs + refs}}, {
        "load_artifact": lambda ref: objects[ref["sha256"]],
    })
    attached = [item for item in content if item["type"] == "image_url"]
    assert len(attached) == 2
    statuses = json.loads(content[0]["text"])["evidence"]["visual_inputs"]
    assert [item["status"] for item in statuses[:5]] == ["attached", "attached", *["not_attached"] * 3]
    assert statuses[0] == statuses[5]


@pytest.mark.postgres
def test_legacy_dedup_keeps_historical_references_readable_and_is_atomic(pg_env):
    store = ArtifactStore(pg_env.tx, "alpha")
    keys = ["ma/replay/first/image", "ma/replay/second/image"]

    async def seed(conn):
        for key in keys:
            await store.store.put(conn, key, PNG)
    _run(pg_env, "alpha", seed)

    async def abort(conn):
        await ArtifactStore(pg_env.tx, "alpha").compact_legacy(conn, keys[0])
        raise RuntimeError("rollback")
    with pytest.raises(RuntimeError, match="rollback"):
        _run(pg_env, "alpha", abort)

    async def exercise(conn):
        assert await conn.fetchval(f"SELECT count(*) FROM {pg_env.schema}.storage_object_aliases") == 0
        for key in keys:
            await store.compact_legacy(conn, key)
            assert await store.store.get(conn, key) == PNG
        await store.compact_legacy(conn, keys[0])
        assert await conn.fetchval(f"SELECT count(*) FROM {pg_env.schema}.storage_objects") == 1
        assert await conn.fetchval(f"SELECT count(*) FROM {pg_env.schema}.storage_object_aliases") == 2
    _run(pg_env, "alpha", exercise)
    with pytest.raises(FileNotFoundError):
        _run(pg_env, "beta", lambda c: PostgresObjectStore(pg_env.tx, "beta").get(c, keys[0]))


@pytest.mark.postgres
def test_legacy_case_externalizes_images_without_changing_verdict_or_source(pg_env):
    repo = ReplayRepository(pg_env.tx)
    image = "data:image/png;base64," + base64.b64encode(PNG).decode()
    artifact = {"path": "frame.png", "sha256": hashlib.sha256(PNG).hexdigest(),
                "evidence": {"kind": "image", "available": True, "images": [image, image]}}
    result = {"verdict": "inconclusive", "cases": [{"baseline": {"artifacts": [artifact, artifact]}}]}
    before = copy.deepcopy(result)

    async def exercise(conn):
        await repo.accept(conn, tenant_id="alpha", domain="skill", run_id="run",
                          subject_id="demo", request={}, payload={})
        await repo.save_case(conn, tenant_id="alpha", domain="skill", run_id="run",
                             case={"case_id": "case"}, result=result)
        actual = (await repo.cases(conn, "skill", "run"))["case"]
        await repo.finish(conn, "skill", "run", actual)
        assert actual == (await repo.get(conn, "skill", "run"))["result"]
        assert actual["verdict"] == "inconclusive"
        assert "data:image" not in json.dumps(actual)
        artifacts = actual["cases"][0]["baseline"]["artifacts"]
        assert len(artifacts) == 1 and len(artifacts[0]["evidence"]["image_refs"]) == 1
        ref = artifacts[0]["evidence"]["image_refs"][0]
        assert await ArtifactStore(pg_env.tx, "alpha").load(conn, ref) == PNG
        assert await conn.fetchval(f"SELECT count(*) FROM {pg_env.schema}.storage_objects") == 1

    _run(pg_env, "alpha", exercise)
    assert result == before


@pytest.mark.postgres
def test_skill_case_checkpoint_replaces_interrupted_pair_only_for_the_same_inputs(pg_env):
    repo = ReplayRepository(pg_env.tx)
    case = {"case_id": "case", "query": "Frozen task"}
    interrupted = {"status": "evaluated", "cases": [{"baseline": {"status": "execution_incomplete"}}]}
    recovered = {"status": "evaluated", "cases": [{"baseline": {"status": "completed"}}]}

    async def exercise(conn):
        await repo.accept(conn, tenant_id="alpha", domain="skill", run_id="run",
                          subject_id="demo", request={}, payload={})

        async def save(inputs, result):
            await repo.save_case(conn, tenant_id="alpha", domain="skill", run_id="run", case=inputs, result=result)
            return (await repo.cases(conn, "skill", "run"))["case"]

        assert await save(case, interrupted) == interrupted
        assert await save({**case, "query": "Different task"}, recovered) == interrupted
        assert await save(case, recovered) == recovered
        assert await save(case, interrupted) == recovered

    _run(pg_env, "alpha", exercise)


@pytest.mark.postgres
def test_historical_migration_preserves_hashes_verdicts_and_lossless_archive(pg_env):
    from scripts.migrate_replay_media import migrate

    image = "data:image/png;base64," + base64.b64encode(PNG).decode()
    result = {"verdict": "inconclusive", "artifacts": [
        {"path": "image.png", "evidence": {"kind": "image", "images": [image]}}
    ]}
    repo = ReplayRepository(pg_env.tx)

    async def seed(conn):
        await repo.accept(conn, tenant_id="alpha", domain="skill", run_id="old",
                          subject_id="demo", request={}, payload={})
        await conn.execute(
            f"INSERT INTO {pg_env.schema}.skill_replay_cases "
            "(tenant_id,run_id,case_id,input_hash,result,result_hash) VALUES($1,$2,$3,$4,$5::jsonb,$6)",
            "alpha", "old", "case", stable_hash({}), json.dumps(result), stable_hash(result),
        )
    _run(pg_env, "alpha", seed)
    preview = pg_env.tx.pool.run(migrate(pg_env.tx, "alpha"))
    assert preview["results"]["skill_replay_cases"]["selected"] == 1
    _run(pg_env, "alpha", lambda conn: conn.execute(
        f"INSERT INTO {pg_env.schema}.worker_tasks(tenant_id,task_id,kind,status) "
        "VALUES('alpha','busy','skill.validate','running')",
    ))
    with pytest.raises(RuntimeError, match="active Replay"):
        pg_env.tx.pool.run(migrate(pg_env.tx, "alpha", apply=True))
    _run(pg_env, "alpha", lambda conn: conn.execute(
        f"UPDATE {pg_env.schema}.worker_tasks SET status='succeeded' WHERE task_id='busy'",
    ))
    pg_env.tx.pool.run(migrate(pg_env.tx, "alpha", apply=True))

    async def verify(conn):
        actual = (await repo.cases(conn, "skill", "old"))["case"]
        assert actual["verdict"] == result["verdict"] and "data:image" not in json.dumps(actual)
        archive = actual["_media_archive"]
        compressed = await PostgresObjectStore(pg_env.tx, "alpha").get(conn, archive["object_ref"])
        original = gzip.decompress(compressed)
        assert json.loads(original) == result
        assert hashlib.sha256(original).hexdigest() == archive["original_sha256"] == stable_hash(result)
    _run(pg_env, "alpha", verify)
    again = pg_env.tx.pool.run(migrate(pg_env.tx, "alpha", apply=True))
    assert again["results"]["skill_replay_cases"]["selected"] == 0


@pytest.mark.postgres
@pytest.mark.parametrize("damage", ["missing", "bytes", "reference", "size"])
def test_visual_load_fails_closed(pg_env, damage):
    store = ArtifactStore(pg_env.tx, "alpha")
    ref = _run(pg_env, "alpha", lambda c: store.save(c, "image.png", PNG))
    if damage == "missing":
        _run(pg_env, "alpha", lambda c: c.execute(
            f"DELETE FROM {pg_env.schema}.storage_objects WHERE key=$1", ref["object_ref"],
        ))
    elif damage == "bytes":
        _run(pg_env, "alpha", lambda c: PostgresObjectStore(pg_env.tx, "alpha").put(c, ref["object_ref"], b"changed"))
    elif damage == "reference":
        ref["object_ref"] = "private/other-file"
    else:
        ref["size"] += 1
    with pytest.raises((ValueError, FileNotFoundError)):
        judge_content({"evidence": {"image_refs": [ref]}}, {
            "load_artifact": lambda ref: _run(pg_env, "alpha", lambda c: store.load(c, ref)),
        })


@pytest.mark.postgres
def test_model_boundary_loads_unique_visuals_and_download_checks_tenant(pg_env):
    store = ArtifactStore(pg_env.tx, "alpha")
    ref = _run(pg_env, "alpha", lambda c: store.save(c, "image.png", PNG))
    reads = []

    def load(ref):
        reads.append(ref["sha256"])
        return _run(pg_env, "alpha", lambda c: store.load(c, ref))

    payload = {"artifacts": [{"evidence": {"image_refs": [reference(ref), reference(ref)]}}]}
    content = judge_content(payload, {"load_artifact": load})
    assert reads == [ref["sha256"]]
    assert len([item for item in content if item["type"] == "image_url"]) == 1
    assert "data:image" not in json.dumps(payload) and ref["sha256"] in content[0]["text"]
    # Exercise the actual route under the same tenant scope used by middleware.
    app = FastAPI()
    app.include_router(create_router(SimpleNamespace(tx=pg_env.tx)))

    @app.middleware("http")
    async def identity(request, call_next):
        token = set_current_tenant(TenantContext(request.headers.get("x-test-tenant", "alpha")))
        try:
            return await call_next(request)
        finally:
            reset_current_tenant(token)

    with TestClient(app) as client:
        response = client.get("/api/replay-artifacts/" + ref["sha256"])
        assert response.status_code == 200 and response.content == PNG
        assert client.get("/api/replay-artifacts/" + ref["sha256"],
                          headers={"x-test-tenant": "beta"}).status_code == 404

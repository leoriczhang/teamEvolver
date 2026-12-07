"""Confirmed MA evidence must survive pods and a skipped legacy batch without duplicate proposals."""
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from team_skills.evolution.evidence_range import matches, range_inputs, validate_ranges
from team_skills.evolution.repository import EvolutionRepository
from team_skills.evolution.schedule import evolution_tick
from teamEvolver.config_runtime import ConfigRepository
from tests.support.app import H, _login, _pod
from tests.support.postgres import _run

RULE = {"connection_id": "ma-test", "skill_id": "native-film", "skill_name": "film",
        "min_version": 55, "since": "2026-11-29T00:00:00+08:00"}


def test_range_requires_confirmed_identity_and_uses_business_time():
    rule, = validate_ranges([RULE])
    row = {"decision": "valuable", "business_time": datetime.fromisoformat(RULE["since"]),
           "meta": {"ma_connection_id": "ma-test", "used_skill_versions": [{"skill_id": "native-film", "version": 55}]}}
    assert matches(row, rule)
    assert not matches(row, {**rule, "min_version": 56})
    assert not matches(row, {**rule, "skill_id": "another-film"})
    assert not matches(row, {**rule, "connection_id": "another-ma"})
    assert not matches(row, {**rule, "since": "2026-11-29T00:00:01+08:00"})
    row["meta"]["used_skill_versions"][0]["version"] = None
    assert not matches(row, rule)
    assert matches(row, {**rule, "min_version": None})
    for invalid in ([{**RULE, "since": "2026-11-29"}], [RULE, RULE], [{**RULE, "min_version": True}]):
        with pytest.raises(ValueError):
            validate_ranges(invalid)


@pytest.mark.postgres
def test_confirmed_settings_pin_range_across_pods(pg_env, tmp_path, monkeypatch):
    url = "/api/skill-evolution/settings"
    with _pod(pg_env, tmp_path, monkeypatch, pod="a") as a:
        _login(a, bootstrap=True)
        initial = a.get(url, headers=H).json()
        assert initial["evolve"]["ma_evidence_ranges"] == []
        update = {"revision": initial["revision"], "evolve": {"ma_evidence_ranges": [RULE]}}
        assert a.put(url, headers=H, json=update).status_code == 200
        assert a.put(url, headers=H, json=update).status_code == 409
        preview = a.get("/api/skill-evolution/preview", headers=H)
        assert preview.status_code == 200, preview.text
        assert preview.json()["eligible"] == preview.json()["batch"] == preview.json()["remaining"] == 0
        job = a.post("/api/skill-evolution/trigger", headers=H, json={}).json()["job_id"]
        assert a.get("/api/skill-evolution/preview", headers=H).json()["active_job_id"] == job
    with _pod(pg_env, tmp_path, monkeypatch, pod="b") as b:
        _login(b, bootstrap=False)
        saved = b.get(url, headers=H).json()
        assert saved["evolve"]["ma_evidence_ranges"] == validate_ranges([RULE])
        assert b.put(url, headers=H, json={"revision": saved["revision"],
                                          "evolve": {"ma_evidence_ranges": []}}).status_code == 200
    cmd = _run(pg_env, "default", lambda c: EvolutionRepository(pg_env.tx).command(c, job))
    assert cmd["payload"]["config"]["ma_evidence_ranges"] == validate_ranges([RULE])


@pytest.mark.postgres
def test_scope_before_limit_and_only_recover_boundary_skip_once(pg_env):
    repo = EvolutionRepository(pg_env.tx)
    schema = repo.schema
    payload = {"config": {"ma_evidence_ranges": [RULE], "evolution_max_sessions": 1},
               "accepted_at": "2027-01-01T00:00:00+00:00"}

    async def check(conn):
        for index, (sid, version) in enumerate([("old", 54), ("unknown", None), ("used", 55), ("recover", 59)]):
            meta = {"used_skills": ["film"], "ma_connection_id": "ma-test",
                    "used_skill_versions": [{"skill_id": "native-film", "name": "film", "version": version}]}
            await conn.execute(
                f"INSERT INTO {schema}.sessions "
                "(tenant_id,session_id,decision,business_time,ingested_at,content_hash,meta) "
                "VALUES ('alpha',$1,'valuable',$2,$3,'hash',$4::jsonb)", sid,
                datetime(2026, 12, 1, tzinfo=timezone.utc), datetime(2026, 12, 4, 0, index, tzinfo=timezone.utc),
                json.dumps(meta),
            )
        for sid, action in [("used", "candidate_created"), ("recover", "skip")]:
            group = {"skill_name": "film", "action": action, "session_ids": [] if action == "skip" else [sid],
                     "rationale": "Previous Skill Evidence archived after manual update"}
            await conn.execute(
                f"INSERT INTO {schema}.skill_commands "
                "(tenant_id,command_id,kind,request_hash,payload_hash,payload,result) "
                "VALUES ('alpha',$1,'skill.evolve','','','{}',$2::jsonb)", sid, json.dumps({"evolutions": [group]}),
            )
            await repo.consume(conn, tenant_id="alpha", command_id=sid,
                               sessions=[{"session_id": sid, "content_hash": "hash"}])
        selected = await range_inputs(conn, repo, pg_env.tx, payload)
        assert [s["session_id"] for s in selected] == ["recover"]
        assert selected[0]["ma_evidence_ranges"] == [RULE]
        await repo.record_range_receipts(conn, "alpha", "next", selected)
        assert await range_inputs(conn, repo, pg_env.tx, payload) == []

    _run(pg_env, "alpha", check)


@pytest.mark.postgres
def test_automatic_tick_only_dispatches_for_matching_inputs(pg_env):
    repo = ConfigRepository(pg_env.tx)
    services = SimpleNamespace(tx=pg_env.tx, extras={"config_repo": repo})
    from teamEvolver.runtime.repository import WorkerTaskRepository
    services.tasks = WorkerTaskRepository(pg_env.tx)
    schema = pg_env.tx.pool.schema

    async def setup(conn):
        current = await repo.read_tenant_module(conn, "skills")
        await repo.write_tenant_module(conn, module="skills", expected_revision=current.revision,
                                       config={**current.config, "ma_evidence_ranges": [RULE],
                                               "evolution_trigger_mode": "automatic"})
        for i in range(2):
            await conn.execute(
                f"INSERT INTO {schema}.sessions "
                "(tenant_id,session_id,user_id,decision,business_time,content_hash,meta) "
                "VALUES ('alpha',$1,$1,'valuable','2026-12-01 00:00:00+00','hash',$2::jsonb)",
                f"session{i}", json.dumps({
                    "used_skills": ["film"], "ma_connection_id": "ma-test",
                    "used_skill_versions": [{"name": "film", "skill_id": "native-film", "version": 45}],
                }),
            )
    _run(pg_env, "alpha", setup)
    assert pg_env.tx.pool.run(evolution_tick(services, tenant_id="alpha"))["state"] == "insufficient_sessions"
    _run(pg_env, "alpha", lambda c: c.execute(
        f"UPDATE {schema}.sessions SET meta=jsonb_set(meta,'{{used_skill_versions,0,version}}','59')"))
    dispatched = pg_env.tx.pool.run(evolution_tick(services, tenant_id="alpha"))
    assert dispatched["state"] == "enqueued"
    cmd = _run(pg_env, "alpha", lambda c: EvolutionRepository(pg_env.tx).command(c, dispatched["job_id"]))
    assert cmd["payload"]["config"]["ma_evidence_ranges"] == [RULE]


@pytest.mark.postgres
def test_preview_and_automatic_batches_respect_ma_connection(pg_env):
    from teamEvolver.runtime.repository import WorkerTaskRepository

    configs = ConfigRepository(pg_env.tx)
    repo = EvolutionRepository(pg_env.tx)
    services = SimpleNamespace(tx=pg_env.tx, extras={"config_repo": configs}, tasks=WorkerTaskRepository(pg_env.tx))
    rules = [RULE, {**RULE, "connection_id": "ma-other", "skill_id": "other-film"}]

    async def archive(conn, sid, rule, minute):
        await conn.execute(
            f"INSERT INTO {repo.schema}.sessions "
            "(tenant_id,session_id,user_id,decision,business_time,ingested_at,content_hash,meta) "
            "VALUES ('alpha',$1,$1,'valuable',$2,$2,'hash',$3::jsonb)",
            sid, datetime(2026, 12, 4, 0, minute, tzinfo=timezone.utc),
            json.dumps({"used_skills": ["film"], "ma_connection_id": rule["connection_id"],
                        "used_skill_versions": [{"name": "film", "skill_id": rule["skill_id"], "version": 59}]}),
        )

    async def setup(conn):
        await archive(conn, "a1", rules[0], 0)
        await archive(conn, "b1", rules[1], 1)
        selection = {"config": {"evolution_max_sessions": 100}, "connection_id": "ma-test",
                     "accepted_at": "2027-01-01T00:00:00+00:00"}
        assert (await range_inputs(conn, repo, pg_env.tx, selection, preview=True))["eligible"] == 1
        assert [row["session_id"] for row in await range_inputs(conn, repo, pg_env.tx, selection)] == ["a1"]
        current = await configs.read_tenant_module(conn, "skills")
        await configs.write_tenant_module(
            conn, module="skills", expected_revision=current.revision,
            config={**current.config, "ma_evidence_ranges": rules, "evolution_trigger_mode": "automatic"},
        )

    _run(pg_env, "alpha", setup)
    assert pg_env.tx.pool.run(evolution_tick(services, tenant_id="alpha"))["state"] == "insufficient_sessions"
    _run(pg_env, "alpha", lambda conn: archive(conn, "b2", rules[1], 2))
    dispatched = pg_env.tx.pool.run(evolution_tick(services, tenant_id="alpha"))
    assert dispatched["state"] == "enqueued"
    cmd = _run(pg_env, "alpha", lambda conn: repo.command(conn, dispatched["job_id"]))
    assert cmd["payload"]["connection_id"] == "ma-other"
    selected = _run(pg_env, "alpha", lambda conn: range_inputs(conn, repo, pg_env.tx, cmd["payload"]))
    assert [row["session_id"] for row in selected] == ["b1", "b2"]

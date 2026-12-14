"""A Prompt-only run keeps a real Skill subject and uses only its profile's observed Traces."""
from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from session_ingestion.queries import SessionQueries
from session_ingestion.schemas import session_payload_hash
from team_skills.config import BundleLimits
from team_skills.evolution.repository import EvolutionRepository
from team_skills.handlers import register_handlers
from team_skills.library.repository import SkillLibraryRepository
from teamEvolver.config_runtime import ConfigRepository
from teamEvolver.runtime.services import build_services
from teamEvolver.runtime.worker import process_once
from tests.support.app import H, _login, _pod
from tests.support.execution import profile_raw
from tests.support.execution_feedback import analyzed_source
from tests.support.postgres import _run
from tests.support.skills import _skill_md

pytestmark = pytest.mark.postgres


def mixed_source(sid, *, first_skill="demo"):
    session = analyzed_source(sid)
    provenance = session["provenance"]
    ref_template = provenance["trace_revisions"][0]
    turn_template = session["turns"][0]
    provenance.update(source_session_key=sid, target_trace_refs=[], trace_revisions=[])
    session["turns"] = []
    for number, pid in enumerate(("a", "b"), start=1):
        ref = {**ref_template, "source_session_key": sid, "trace_id": f"{sid}-{pid}"}
        provenance["trace_revisions"].append(ref)
        provenance["target_trace_refs"].append(ref)
        message = {"role": "user", "content": f"Request from {pid}"}
        session["turns"].append({
            **turn_template, "turn_num": number, "source_trace_id": ref["trace_id"], "messages": [message],
            "used_skills": [first_skill if pid == "a" else "demo"],
            "request_context": {
                "evidence_level": "generation_input",
                "execution_binding": {"evidence_level": "upstream_metadata", "execution_profile_id": pid},
                "generation_requests": [{"input": [{"role": "system", "content": "Prompt " + pid}, message]}],
            },
        })
    session["messages"] = [m for turn in session["turns"] for m in turn["messages"]]
    return session


def test_bound_prompt_selects_current_and_historical_targets_and_consumes_per_profile(pg_env, tmp_path, monkeypatch):
    repo = EvolutionRepository(pg_env.tx)
    archive = {sid: mixed_source(sid, first_skill=skill) for sid, skill in (
        ("a-unrelated", "other-skill"), ("current", "demo"), ("later", "demo"),
    )}
    old = mixed_source("historical")
    stale = mixed_source("current")
    for ref in stale["provenance"]["trace_revisions"]:
        ref["revision"] = "obsolete"
    observed = []

    async def planner(*, name, sessions, **kwargs):
        observed.append((name, sessions))
        return {"action": "skip", "rationale": "No Prompt edit needed"}

    async def synthesize(**kwargs):
        return []

    services = build_services(role="worker", tx=pg_env.tx, handlers=register_handlers(), extras={
        "skill_planner": planner, "replay_case_synthesizer": synthesize,
        "session_payloads": SimpleNamespace(get_session=lambda ref: copy.deepcopy(archive[ref])),
    })

    async def seed(conn):
        await SkillLibraryRepository(pg_env.tx).commit_bundle(
            conn, tenant_id="default", name="demo", bundle={"SKILL.md": _skill_md("demo")},
            mutation_id="bound-prompt-skill", limits=BundleLimits(),
        )
        configs = ConfigRepository(pg_env.tx)
        settings = await configs.read_tenant_module(conn, "skills")
        await configs.write_tenant_module(conn, module="skills", expected_revision=settings.revision, config={
            **settings.config, "min_group_sessions": 1, "min_group_users": 1,
            "evolution_max_sessions": 1, "auto_evaluate": False,
        })
        for sid, session in archive.items():
            await conn.execute(
                f"INSERT INTO {pg_env.schema}.sessions(tenant_id,session_id,user_id,decision,content_ref,content_hash) "
                "VALUES('default',$1,'user-1','valuable',$1,$2)", sid, session_payload_hash(session),
            )
        await repo.record_evidence(conn, tenant_id="default", name="demo", sessions=[
            {**s, "content_hash": session_payload_hash(s)} for s in (old, stale)
        ])

    _run(pg_env, "default", seed)
    with _pod(pg_env, tmp_path, monkeypatch, pod="bound-prompt") as client:
        _login(client, bootstrap=True)
        for pid in ("a", "b"):
            raw = profile_raw(pid)
            raw.update(affected_skill_ids=["demo"], components=[
                {"component_id": f"main-{pid}", "kind": "agent_prompt", "slot": "system",
                 "order": 0, "content": "Prompt " + pid},
            ])
            assert client.post("/api/skill-evolution/execution-profiles", headers=H, json=raw).status_code == 201

        for pid, ids, count in (("a", ["a-unrelated", "current"], 1), ("b", ["current"], 1),
                                ("a", ["a-unrelated", "current"], 0), ("b", ["later"], 1)):
            response = client.post("/api/skill-evolution/trigger", headers=H, json={
                "allowed_modules": ["prompt"], "execution_profile_id": pid, "session_ids": ids,
            })
            assert response.status_code == 202, response.text
            pg_env.tx.pool.run(process_once(services, owner_id="bound-prompt", kinds=["skill.evolve"]))
            command = _run(pg_env, "default", lambda conn: repo.command(conn, response.json()["job_id"]))
            assert command["result"]["received_sessions"] == count
            assert command["result"]["candidates_queued"] == 0

    expected = [("a", ["current", "historical"]), ("b", ["current", "historical"]),
                ("b", ["later", "current", "historical"])]
    for (name, sessions), (pid, source_ids) in zip(observed, expected, strict=True):
        assert name == "demo"
        assert [s["session_id"] for s in sessions] == source_ids
        for s in sessions:
            assert [r["trace_id"] for r in s["provenance"]["target_trace_refs"]] == [f"{s['session_id']}-{pid}"]
            assert s["messages"] == [{"role": "user", "content": f"Request from {pid}"}]
            assert s["provenance"]["target_trace_refs"][0]["revision"] == "fact-revision"
    rows = _run(pg_env, "default", lambda conn: conn.fetch(
        f"SELECT session_id,consumption_scope FROM {pg_env.schema}.skill_evolution_sessions "
        "ORDER BY consumption_scope,session_id"))
    assert [(r["session_id"], r["consumption_scope"]) for r in rows] == [
        ("current", "execution:a"), ("current", "execution:b"), ("later", "execution:b"),
    ]


def test_scoped_history_tracks_current_archive_without_replacing_it_on_late_or_repeat_writes(pg_env):
    repo = EvolutionRepository(pg_env.tx)
    queries = SessionQueries(pg_env.tx)
    key = "prompt-skill/a/demo"
    first = mixed_source("same")
    second = copy.deepcopy(first)
    second["turns"][0]["response_text"] = "Revised response"
    for session in (first, second):
        session["content_hash"] = session_payload_hash(session)

    async def archive(conn, session):
        await conn.execute(
            f"INSERT INTO {pg_env.schema}.sessions(tenant_id,session_id,user_id,decision,content_ref,content_hash) "
            "VALUES('default','same','user-1','valuable','same',$1) "
            "ON CONFLICT (tenant_id,session_id) DO UPDATE SET content_hash=EXCLUDED.content_hash,ingested_at=now()",
            session["content_hash"],
        )

    def record(session):
        async def persist(conn):
            heads = await queries.lock_evolution_versions(conn, ["same"])
            await repo.record_evidence(conn, tenant_id="default", name=key, sessions=[session], current_versions=heads)
            return tuple(await conn.fetchrow(
                f"SELECT content_hash,captured_at FROM {pg_env.schema}.skill_evidence WHERE skill_name=$1", key,
            ))
        return _run(pg_env, "default", persist)

    _run(pg_env, "default", lambda c: archive(c, first))
    assert record(first)[0] == first["content_hash"]
    _run(pg_env, "default", lambda c: archive(c, second))
    current = record(second)
    assert current[0] == second["content_hash"]
    assert record(first) == current
    assert record(second) == current
    history = _run(pg_env, "default", lambda c: repo.evidence(c, key, include_source=True))
    assert history[0]["turns"][0]["response_text"] == "Revised response"

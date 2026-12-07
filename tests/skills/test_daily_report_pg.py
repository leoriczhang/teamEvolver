"""Daily report boundaries, revision evidence, and tenant isolation on PostgreSQL."""

import json
from datetime import datetime, timezone

import pytest

from team_skills.candidates.repository import CandidateRepository
from team_skills.config import BundleLimits
from team_skills.evolution.repository import EvolutionRepository
from team_skills.handlers import daily_report
from team_skills.library.bundle import diff_skill_bundles
from teamEvolver.runtime.services import build_services
from tests.support.app import H, _login, _pod
from tests.support.postgres import _run
from tests.support.skills import _skill_md

URL = "/api/skill-evolution/daily-report"
DAY = "2025-08-04"
START = datetime(2025, 8, 3, 16, tzinfo=timezone.utc)
END = datetime(2025, 8, 4, 16, tzinfo=timezone.utc)


@pytest.mark.postgres
def test_daily_report_preserves_revision_evidence_and_beijing_tenant_scope(pg_env, tmp_path, monkeypatch):
    async def seed(conn):
        schema = pg_env.schema
        ma = '{"ma_connection_id":"ma","ma_parent_session_id":"parent","title":"原始访谈"}'
        await conn.executemany(
            f"INSERT INTO {schema}.sessions (tenant_id, session_id, decision, meta, ingested_at)"
            " VALUES ('default',$1,$2,$3::jsonb,$4)",
            [("one", "valuable", ma, START), ("two", "valuable", ma, START),
             ("other-connection", "valuable", ma.replace('"ma"', '"mb"'), START),
             ("parent", "valuable", "{}", START), ("old", "valuable", "{}", START.replace(hour=15)),
             ("bad", "skipped", "{}", START), ("tomorrow", "valuable", "{}", END)],
        )
        await conn.executemany(
            f"INSERT INTO {schema}.skill_evolution_sessions "
            "(tenant_id, session_id, content_hash, command_id, consumed_at) VALUES ('default',$1,$2,'evolve:1',$3)",
            [("old", "hash1", START), ("old", "hash2", START), ("one", "hash1", END)],
        )
        repo = CandidateRepository(pg_env.tx)
        before = {"SKILL.md": _skill_md("demo", "Before evolution")}
        after = {"SKILL.md": _skill_md("demo", "After evolution")}
        latest = {"SKILL.md": _skill_md("demo", "Newest text")}
        item = await repo.create(
            conn, tenant_id="default", skill_name="demo", bundle=after, limits=BundleLimits(),
            detail={"rationale": "Original reason", "session_ids": ["one"],
                    "bundle_diff": diff_skill_bundles(before, after)},
        )
        cid = item["candidate_id"]
        await repo.create(
            conn, tenant_id="default", skill_name="demo", bundle=latest, limits=BundleLimits(),
            detail={"rationale": "Latest reason", "session_ids": ["two"],
                    "bundle_diff": diff_skill_bundles(after, latest)},
        )
        await repo.record_verdict(
            conn, tenant_id="default", candidate_id=cid, revision=2, verdict="accept",
            evaluation={"replay": {"validation_method": "experience_review", "ab_verdict": "not_run"}},
        )
        await repo.transition(
            conn, tenant_id="default", candidate_id=cid, to_status="published",
            actor="test", published_version=4,
        )
        await conn.execute(
            f"UPDATE {schema}.skill_candidate_events SET created_at=$1,"
            " detail=CASE WHEN kind='revised' THEN detail-'prompt_changes' ELSE detail END",
            START,
        )
        return cid

    cid = _run(pg_env, "default", seed)
    with _pod(pg_env, tmp_path, monkeypatch, pod="daily-report") as client:
        assert client.get(URL, headers=H).status_code == 401
        _login(client, bootstrap=True)
        response = client.get(URL, params={"day": DAY, "limit": 1, "offset": 1}, headers=H)
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["valuable"]["rows"] == 4
        assert report["valuable"]["logical_sessions"] == 3
        assert report["consumed_sessions"] == 1
        assert report["activity_count"] == 2
        [original] = report["events"]
        assert original["candidate_id"] == cid and original["revision"] == 1
        assert original["prompt_changes"]["rationale"] == "Original reason"
        assert original["prompt_changes"]["files"][0]["excerpt"] == ["-Before evolution", "+After evolution"]
        current = client.get(URL, params={"day": DAY, "limit": 1}, headers=H).json()["events"][0]
        assert current["revision"] == 2 and current["prompt_changes"]["rationale"] == "Latest reason"
        outcomes = client.get(URL, params={"day": DAY, "section": "outcomes"}, headers=H).json()["events"]
        assert [event["kind"] for event in outcomes] == ["published", "verdict"]
        assert outcomes[0]["published_version"] == 4
        assert outcomes[1]["validation_method"] == "experience_review"
        assert outcomes[1]["ab_verdict"] == "not_run"
        brief = client.get(URL, params={"day": DAY, "section": "brief"}, headers=H).json()
        assert "previous" not in brief and "valuable" not in brief and "consumed_sessions" not in brief
        historical = next(e for e in brief["events"] if e["revision"] == 1)
        assert historical["sources"][0]["session_id"] == "one"
        assert historical["sources"][0]["native_session_id"] == "parent"
        assert historical["sources"][0]["title"] == "原始访谈"
        updated = next(e for e in brief["events"] if e["kind"] == "revised")
        assert updated["previous_revision"] == 1
        assert updated["sources"][0]["session_id"] == "two"
        assert client.get(URL, params={"day": DAY, "section": "replays"}, headers=H).json()["replays"] == []
        job = client.post(f"{URL}/summary", params={"day": DAY}, json=["run-one"], headers=H)
        assert job.status_code == 202, job.text
        job_id = job.json()["job_id"]
        again = client.post(f"{URL}/summary", params={"day": DAY}, json=["run-one", "run-one"], headers=H)
        assert again.json()["job_id"] == job_id
        status = client.get(job.json()["status_url"], headers=H).json()
        assert status["kind"] == "skill.daily_report"
        assert client.post(f"{URL}/summary", params={"day": DAY}, json=[], headers=H).status_code == 422
        other = client.get(URL, params={"day": DAY}, headers={"X-Tenant-Id": "alpha"}).json()
        assert other["tenant_id"] == "alpha" and other["valuable"]["rows"] == 0 and not other["events"]
        assert client.get(URL, params={"day": DAY}).status_code == 403


@pytest.mark.postgres
def test_daily_brief_reads_archived_note_bodies_and_does_not_repeat_publication(pg_env, tmp_path, monkeypatch):
    prefix = "references/experience/"
    before = {"SKILL.md": _skill_md("demo", "Always transcode."), f"{prefix}existing.md": "Previous advice.",
              f"{prefix}old-name.md": "Same note after renaming."}
    note_paths = [f"{prefix}new-{i:02}.md" for i in range(22)]
    after = {
        "SKILL.md": _skill_md("demo", "Check playback before delivery."),
        f"{prefix}existing.md": "Updated advice.",
        f"{prefix}renamed.md": before[f"{prefix}old-name.md"],
        **{path: "\n".join([f"# {path}", *(["Intro"] * 10), "Check edge quality before delivery."])
           for path in note_paths},
    }
    # Change one note later so the summary must read its archived revision, not current candidate bytes.
    latest = {**after, note_paths[0]: "A later revision used a different test."}

    async def seed(conn):
        repo = CandidateRepository(pg_env.tx)
        candidate = await repo.create(
            conn, tenant_id="default", skill_name="demo", bundle=after, limits=BundleLimits(),
            detail={"bundle_diff": diff_skill_bundles(before, after), "experience_batch": {"sources": [
                {"path": note_paths[-1], "sources": [{"session_id": "new-note-source"}]},
            ]}}, actor="experience-distillation",
        )
        await repo.create(conn, tenant_id="default", skill_name="demo", bundle=latest, limits=BundleLimits(),
                          detail={"bundle_diff": diff_skill_bundles(before, latest)})
        await repo.transition(conn, tenant_id="default", candidate_id=candidate["candidate_id"],
                              to_status="published", actor="test", published_version=2)
        await conn.execute(f"UPDATE {pg_env.schema}.skill_candidate_events SET created_at=$1", START)

    class Model:
        async def chat(self, messages, **kwargs):
            rows = json.loads(messages[1]["content"])
            if kwargs["trace_name"].endswith(".changes"):
                [row] = rows
                assert "+Check playback" in row["evidence"]
                return json.dumps({"changes": [
                    {"reference": row["reference"], "action": "deleted", "text": "移除强制转码。"},
                    {"reference": row["reference"], "action": "added", "text": "交付前检查可播放性。"},
                ]})
            assert all("Check edge quality before delivery." in row["body"] for row in rows)
            return json.dumps({"experiences": [
                {"reference": row["reference"], "text": "交付前检查边缘质量。"} for row in rows
            ]})

    async def model_for(*args):
        return Model()

    monkeypatch.setattr("team_skills.reports.summary.model_for", model_for)
    _run(pg_env, "default", seed)
    with _pod(pg_env, tmp_path, monkeypatch, pod="daily-brief") as client:
        _login(client, bootstrap=True)
        events = client.get(URL, params={"day": DAY, "section": "brief"}, headers=H).json()["events"]
        keys = sorted(f"{item['candidate_id']}:{item['seq']}" for item in events)
        assert len(keys) == 3
        assert all("brief_evidence" not in item["prompt_changes"] for item in events)
        created = next(item for item in events if item["kind"] == "created")
        assert created["sources"] == [{"session_id": "new-note-source"}]
        job = client.post(f"{URL}/brief-summary", params={"day": DAY}, json=keys, headers=H)
        assert job.status_code == 202, job.text
        job_id = job.json()["job_id"]
        assert client.post(f"{URL}/brief-summary", params={"day": DAY}, json=["bad:-1"], headers=H).status_code == 422

    async def execute():
        services = build_services(role="api", tx=pg_env.tx)
        async with pg_env.tx.tenant_tx("default") as conn:
            task = await services.tasks.claim(conn, owner_id="report-test", lease_seconds=30, task_ids=[job_id])
        await daily_report(task, services)
        async with pg_env.tx.tenant_tx("default") as conn:
            return (await EvolutionRepository(pg_env.tx).command(conn, job_id))["result"]

    result = pg_env.tx.pool.run(execute())
    assert result["event_keys"] == keys and not result["historical_incomplete"]
    assert not result["unavailable"]
    assert [entry["action"] for entry in result["changes"]] == ["deleted", "added"]
    assert sorted(entry["path"] for entry in result["experiences"]) == note_paths
    assert {entry["text"] for entry in result["experiences"]} == {"交付前检查边缘质量。"}

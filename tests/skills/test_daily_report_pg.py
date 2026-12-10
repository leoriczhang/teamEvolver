"""Daily report boundaries, revision evidence, and tenant isolation on PostgreSQL."""

import asyncio
import json
from datetime import date, datetime, timedelta, timezone

import pytest

from team_replay.repository import ReplayRepository
from team_skills.candidates.repository import CandidateRepository
from team_skills.config import BundleLimits
from team_skills.evolution.repository import EvolutionRepository
from team_skills.handlers import daily_report
from team_skills.library.bundle import diff_skill_bundles
from team_skills.reports.snapshot import command_id, daily_report_tick
from teamEvolver.config_runtime import ConfigRepository
from teamEvolver.runtime.services import build_services
from tests.support.app import H, _login, _pod
from tests.support.postgres import _run
from tests.support.skills import _skill_md

URL = "/api/skill-evolution/daily-report"
DAY = "2025-08-04"
START = datetime(2025, 8, 3, 15, tzinfo=timezone.utc)
END = datetime(2025, 8, 4, 15, tzinfo=timezone.utc)


def _services(pg_env):
    services = build_services(role="api", tx=pg_env.tx)
    services.extras["config_repo"] = ConfigRepository(pg_env.tx)
    return services


async def _execute(pg_env, *, now=END):
    services = _services(pg_env)
    await daily_report_tick(services, tenant_id="default", now=now)
    job_id = command_id(date.fromisoformat(DAY))
    async with pg_env.tx.tenant_tx("default") as conn:
        task = await services.tasks.claim(conn, owner_id="report-test", lease_seconds=30, task_ids=[job_id])
    await daily_report(task, services)


@pytest.mark.postgres
def test_scheduler_uses_the_beijing_cutoff_and_deduplicates_per_tenant(pg_env):
    async def schedule():
        services = _services(pg_env)
        repo = EvolutionRepository(pg_env.tx)
        job_id = command_id(END.date())
        await daily_report_tick(services, tenant_id="default", now=END - timedelta(seconds=1))
        async with pg_env.tx.tenant_tx("default") as conn:
            assert await repo.command(conn, job_id) is None
            prior = await repo.command(conn, command_id(END.date() - timedelta(days=1)))
            assert prior["payload"]["end"] == "2025-08-03T23:00:00+08:00"

        ticks = await asyncio.gather(*(daily_report_tick(services, tenant_id="default", now=END) for _ in range(3)))
        assert [tick["state"] for tick in ticks].count("enqueued") == 1
        assert await daily_report_tick(services, tenant_id="default", now=END + timedelta(hours=2)) == {
            "state": "scheduled",
        }
        assert await daily_report_tick(services, tenant_id="alpha", now=END) == {"state": "enqueued"}
        async with pg_env.tx.tenant_tx("default") as conn:
            saved = await repo.command(conn, job_id)
            assert saved["payload"]["start"] == "2025-08-03T23:00:00+08:00"
            assert saved["payload"]["end"] == "2025-08-04T23:00:00+08:00"
            task = await services.tasks.get(conn, task_id=job_id)
            assert task["kind"] == "skill.daily_report"

    pg_env.tx.pool.run(schedule())


@pytest.mark.postgres
def test_daily_report_preserves_revision_evidence_and_beijing_tenant_scope(pg_env, tmp_path, monkeypatch):
    async def seed(conn):
        schema = pg_env.schema
        ma = '{"ma_connection_id":"ma","ma_parent_session_id":"parent","title":"原始访谈"}'
        await conn.executemany(
            f"INSERT INTO {schema}.sessions (tenant_id, session_id, decision, meta, ingested_at)"
            " VALUES ('default',$1,$2,$3::jsonb,$4)",
            [("one", "valuable", ma, START), ("two", "valuable", ma, START)],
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
                    "bundle_diff": diff_skill_bundles(before, latest)},
        )
        await repo.record_verdict(
            conn, tenant_id="default", candidate_id=cid, revision=2, verdict="accept",
            evaluation={"replay": {"validation_method": "experience_review", "ab_verdict": "not_run"}},
        )
        await repo.transition(
            conn, tenant_id="default", candidate_id=cid, to_status="published",
            actor="test", published_version=4,
        )
        retired = await repo.create(conn, tenant_id="default", skill_name="merged", limits=BundleLimits(),
                                    bundle={"SKILL.md": _skill_md("merged", "Old draft")})
        await repo.transition(conn, tenant_id="default", candidate_id=retired["candidate_id"],
                              to_status="archived", actor="evolution", reason="Merged into the final candidate")
        pending = await repo.create(
            conn, tenant_id="default", skill_name="merged", limits=BundleLimits(),
            bundle={"SKILL.md": _skill_md("merged", "Consolidated candidate")},
        )
        await repo.transition(conn, tenant_id="default", candidate_id=pending["candidate_id"],
                              to_status="published", actor="test", published_version=2)
        await conn.execute(
            f"UPDATE {schema}.skill_candidate_events "
            "SET created_at=CASE WHEN kind='transition' AND candidate_id=$3 "
            "THEN $2::timestamptz ELSE $1::timestamptz END,"
            " detail=CASE WHEN kind='revised' THEN detail-'prompt_changes' ELSE detail END",
            START, END, pending["candidate_id"],
        )
        def replay_side(satisfied):
            return {"status": "completed", "ok": True, "checklist_report": {
                "judge": "model", "total": 1, "satisfied_count": int(satisfied), "items": [
                    {"id": "file", "text": "交付视频", "satisfied": satisfied, "evidence": str(satisfied)},
                ],
            }}

        replays = ReplayRepository(pg_env.tx)
        for run_id in ("included", "at-cutoff", "unfinished"):
            await replays.accept(conn, tenant_id="default", domain="skill", run_id=run_id, subject_id="demo",
                                 request={}, payload={"job": {"replay_cases": [{"case_id": "case"}]}})
        for run_id, finished_at in (("included", END - timedelta(seconds=1)), ("at-cutoff", END)):
            await replays.finish(conn, "skill", run_id, {
                "status": "evaluated", "comparison": {"winner": "candidate"},
                "cases": [{"baseline": replay_side(False), "candidate": replay_side(True)}],
            })
            await conn.execute(f"UPDATE {replays.table('skill')} SET finished_at=$2 WHERE run_id=$1",
                               run_id, finished_at)
        return cid

    class Model:
        async def chat(self, messages, **kwargs):
            if kwargs["trace_name"] == "skill.evolution.daily_report":
                [item] = json.loads(messages[1]["content"])
                assert item["category"] == "improved"
                return json.dumps({"groups": [{"title": "交付改善", "finding": "候选交付视频。",
                                               "references": [item["reference"]]}]})
            return '{"changes":[]}'

    async def model_for(*args):
        return Model()

    monkeypatch.setattr("team_skills.reports.snapshot.model_for", model_for)
    cid = _run(pg_env, "default", seed)
    with _pod(pg_env, tmp_path, monkeypatch, pod="daily-report") as client:
        assert client.get(URL, headers=H).status_code == 401
        _login(client, bootstrap=True)
        params = {"day": DAY}
        assert client.get(URL, params=params, headers=H).json()["report"] is None
        assert client.post(f"{URL}/summary", params=params, json=["run-one"], headers=H).status_code == 404
        assert client.post(f"{URL}/brief-summary", params=params, json=["candidate:1"], headers=H).status_code == 404

        async def no_jobs(conn):
            assert not await conn.fetchval(f"SELECT count(*) FROM {pg_env.schema}.worker_tasks")

        _run(pg_env, "default", no_jobs)
        pg_env.tx.pool.run(_execute(pg_env))
        response = client.get(URL, params=params, headers=H)
        assert response.status_code == 200, response.text
        report = response.json()["report"]
        published, candidate = report["events"]
        assert published["kind"] == "published" and published["published_version"] == 4
        assert published["candidate_id"] == cid and published["revision"] == 2
        assert published["prompt_changes"]["rationale"] == "Latest reason"
        assert published["prompt_changes"]["files"][0]["excerpt"] == ["-Before evolution", "+Newest text"]
        assert published["sources"][0]["session_id"] == "two"
        assert published["sources"][0]["native_session_id"] == "parent"
        assert published["sources"][0]["title"] == "原始访谈"
        assert published["verdict"] == "accept" and published["published_by"] == "test"
        assert candidate["kind"] == "candidate" and candidate["skill_name"] == "merged"
        assert candidate["candidate_status"] == "open" and candidate["published_version"] is None
        [replay] = report["replays"]
        assert replay["run_id"] == "included"
        assert "checks" not in replay["cases"][0]
        [finding] = report["summary"]["groups"]["improved"]
        assert finding["evidence"][0]["run_id"] == replay["run_id"]

        async def change_source(conn):
            await conn.execute(f"""UPDATE {pg_env.schema}.sessions SET meta='{{"title":"changed"}}'""")

        _run(pg_env, "default", change_source)
        assert client.get(URL, params=params, headers=H).json()["report"] == report
        other = client.get(URL, params=params, headers={"X-Tenant-Id": "alpha"}).json()
        assert other["tenant_id"] == "alpha" and other["report"] is None
        assert client.get(URL, params=params).status_code == 403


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
    # The final revision supersedes the first; the example must use the published bytes.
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
            [row] = rows
            assert row["path"] == note_paths[0]
            assert "A later revision used a different test." in row["body"]
            return json.dumps({"experiences": [
                {"reference": row["reference"], "text": "最终修订采用了不同检查。"},
            ]})

    async def model_for(*args):
        return Model()

    monkeypatch.setattr("team_skills.reports.snapshot.model_for", model_for)
    _run(pg_env, "default", seed)
    pg_env.tx.pool.run(_execute(pg_env))
    with _pod(pg_env, tmp_path, monkeypatch, pod="daily-brief") as client:
        _login(client, bootstrap=True)
        report = client.get(URL, params={"day": DAY}, headers=H).json()["report"]
        events = report["events"]
        assert len(events) == 1
        assert all("brief_evidence" not in item["prompt_changes"] for item in events)
        [released] = events
        assert released["kind"] == "published" and released["revision"] == 2
        assert released["sources"] == [{"session_id": "new-note-source"}]
    result = report["brief"]
    assert not result["historical_incomplete"]
    assert not result["unavailable"]
    assert [entry["action"] for entry in result["changes"]] == ["deleted", "added"]
    assert sorted(entry["path"] for entry in result["experiences"]) == note_paths
    assert [entry["text"] for entry in result["experiences"] if entry["text"]] == ["最终修订采用了不同检查。"]

"""Candidate console projections preserve tenant, revision, and publication identity."""

import pytest

from team_replay.datasets.repository import DatasetRepository
from team_replay.datasets.schema import CANDIDATE_SOURCE, make_document
from team_replay.repository import ReplayRepository
from team_skills.candidates.repository import CandidateRepository
from team_skills.config import BundleLimits
from tests.support.postgres import _run
from tests.support.replay import bundle


@pytest.mark.postgres
def test_replay_history_matches_frozen_candidate_members_not_skill_name(pg_env):
    repo = ReplayRepository(pg_env.tx)

    async def seed(conn, tenant, run_id, payload):
        await repo.accept(conn, tenant_id=tenant, domain="skill", run_id=run_id, subject_id="demo",
                          request={}, payload=payload)

    def grouped(revision):
        return {"spec": {"metadata": {"candidate_revisions": {"helper": {"id": "selected", "revision": revision}}}}}

    async def home(conn):
        await seed(conn, "alpha", "legacy", {"job": {"job_id": "selected", "candidate_revision": 1}})
        await seed(conn, "alpha", "group-2", grouped(2))
        await seed(conn, "alpha", "group-3", grouped(3))
        await seed(conn, "alpha", "other", {"job": {"job_id": "unrelated"}})
        rows = await repo.skill_history(conn, limit=10, offset=0, candidate_id="selected")
        assert {row["run_id"] for row in rows} == {"legacy", "group-2", "group-3"}
        page = await repo.skill_history(conn, limit=1, offset=1, candidate_id="selected")
        assert page == rows[1:2]
        assert len(await repo.skill_history(conn, limit=10, offset=0)) == 4

    _run(pg_env, "beta", lambda conn: seed(conn, "beta", "foreign", grouped(2)))
    _run(pg_env, "alpha", home)


@pytest.mark.postgres
def test_source_datasets_are_visible_and_match_the_exact_candidate_revision(pg_env):
    repo = DatasetRepository(pg_env.tx)

    async def seed(conn, tenant, dataset_id, candidate, revision):
        return await repo.save(conn, tenant_id=tenant, document=make_document(
            dataset_id=dataset_id, name=dataset_id, cases=[], skills=["demo"], allow_empty=True,
            source={"kind": CANDIDATE_SOURCE, "candidate_id": candidate, "revision": revision},
        ))

    _run(pg_env, "beta", lambda conn: seed(conn, "beta", "foreign", "selected", 2))

    async def home(conn):
        await seed(conn, "alpha", "previous", "selected", 1)
        await seed(conn, "alpha", "correct", "selected", 2)
        await seed(conn, "alpha", "other", "someone-else", 2)
        assert await repo.candidate_sources(conn, "selected", 2) == [{"dataset_id": "correct", "name": "correct"}]

    _run(pg_env, "alpha", home)


@pytest.mark.postgres
def test_publications_follow_decision_time_even_when_older_candidate_was_updated(pg_env):
    repo = CandidateRepository(pg_env.tx)

    async def body(conn):
        ids = {}
        for name in ("older", "newer", "unfinished"):
            candidate = await repo.create(
                conn, tenant_id="alpha", skill_name=name, bundle=bundle(name, "Instructions"), limits=BundleLimits(),
            )
            ids[name] = candidate["candidate_id"]
            if name == "unfinished":
                continue
            await repo.transition(conn, tenant_id="alpha", candidate_id=ids[name], to_status="published",
                                  actor="test", published_version=2)
        await conn.execute(
            f"UPDATE {pg_env.schema}.skill_candidates SET "
            "decided_at=NOW() - INTERVAL '1 day', updated_at=NOW() + INTERVAL '1 day' WHERE candidate_id=$1",
            ids["older"],
        )
        rows, count = await repo.list(conn, scope="published", compact=True)
        assert count == 2
        assert [row["skill_name"] for row in rows] == ["newer", "older"]

    _run(pg_env, "alpha", body)

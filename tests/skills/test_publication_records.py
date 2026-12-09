import json
from datetime import datetime, timedelta, timezone

import pytest

from team_skills.evolution.publication_records import candidate_publication, record
from team_skills.library.provenance import version_provenance
from tests.support.postgres import _run

PASSED = {"total": 3, "all_satisfied": True, "judge": "model", "satisfied_count": 3}
FAILED = {"total": 3, "all_satisfied": False, "judge": "model", "unmet_count": 1}
ITEM = {"candidate_id": "candidate", "skill_name": "demo", "revision": 2, "tree_sha256": "same", "detail": {}}


def test_current_evaluation_covers_only_current_revision_and_distinguishes_trigger():
    evaluation = {"candidate_revision": 2, "status": "evaluated",
                  "replay": {"validation_method": "full_ab", "checklist": {"candidate": PASSED}}}
    edited = [{"kind": "revised", "actor": "editor"}]
    result = record({**ITEM, "evaluation": evaluation}, edited, [], actor="reviewer", current_run="validation")
    assert (result["origin"], result["trigger"], result["verification"]) == ("human_revised", "manual", "passed")
    stale = record({**ITEM, "revision": 3, "evaluation": evaluation}, edited, [], actor="reviewer", confirmed=True)
    assert (stale["verification"], stale["approval"]) == ("not_run", "confirmed")
    auto = record({**ITEM, "evaluation": evaluation}, [], [], actor="evolution", current_run="validation")
    assert (auto["origin"], auto["trigger"], auto["verification"]) == ("te_original", "automatic", "passed")


def test_experience_light_check_and_direct_version_origins():
    evaluation = {"candidate_revision": 2, "validation_method": "experience_only",
                  "static_validation": {"passed": True}}
    assert record({**ITEM, "evaluation": evaluation}, [], [])["verification"] == "experience_checked"
    assert version_provenance(source="console", actor="author")["publication"]["origin"] == "human_authored"
    assert version_provenance(source="console", actor="author", action="rollback")[
        "publication"
    ]["origin"] == "rollback"
    assert "publication" not in version_provenance(source="cloud")
    manual_draft = record({**ITEM, "detail": {"user_modified": True, "publication_origin": "human_authored"}}, [], [])
    assert manual_draft["origin"] == "human_authored"


@pytest.mark.postgres
def test_historical_record_uses_same_package_before_release_and_retains_blocked_runs(pg_env):
    now = datetime.now(timezone.utc)

    async def verify(conn):
        async def save(run_id, content_hash, checklist, *, created=None, finished=None, branch_status="completed"):
            payload = {"spec": {"branches": {"candidate": {"content_hash": content_hash}}}}
            result = {"status": "evaluated", "checklist": {"candidate": checklist},
                      "cases": [{"candidate": {"status": branch_status}}]}
            await conn.execute(
                f"INSERT INTO {pg_env.schema}.skill_replay_runs "
                "(tenant_id,run_id,subject_id,request_hash,input_hash,input,result,created_at,finished_at) "
                "VALUES ('alpha',$1,'demo','','',$2::jsonb,$3::jsonb,$4,$5)",
                run_id, json.dumps(payload), json.dumps(result), created or now - timedelta(hours=2),
                finished or now - timedelta(hours=1),
            )

        await save("same-bytes-pass", "same", PASSED)
        await save("same-bytes-fail", "same", FAILED, branch_status="checklist_incomplete")
        await save("runtime-blocked", "same", FAILED, branch_status="external_blocked")
        await save("wrong-bytes", "old", PASSED)
        await save("later", "same", PASSED, created=now + timedelta(hours=1), finished=now + timedelta(hours=2))
        await save("unfinished-at-release", "same", PASSED, finished=now + timedelta(hours=1))

        published = {**ITEM, "decided_at": now, "decision": {"mode": "force"}}
        events = [{"kind": "transition", "to_status": "published", "actor": "reviewer"}]
        result = await candidate_publication(conn, pg_env.tx, published, events, historical=True)
        assert (result["verification"], result["passed"], result["total"]) == ("partial", 1, 2)
        assert result["approval"] == "confirmed"
        assert {run["run_id"]: run["outcome"] for run in result["runs"]} == {
            "same-bytes-pass": "passed", "same-bytes-fail": "failed", "runtime-blocked": "inconclusive",
            "unfinished-at-release": "inconclusive",
        }
        assert await candidate_publication(
            conn, pg_env.tx, {**published, "decision": {"publication": result}}, events, historical=True,
        ) == result

    _run(pg_env, "alpha", verify)

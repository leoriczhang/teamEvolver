"""Workbench counts reconcile with archived Sessions and verifiable tool receipts."""

import hashlib
import json
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from team_skills.evolution.repository import digest as skill_digest
from teamEvolver.app import create_app
from teamEvolver.operations.workbench_usage import index_archives, usage_receipts
from teamEvolver.runtime import build_services
from teamEvolver.storage.postgres import PostgresObjectStore
from teamEvolver.tenants.registry import TenantContext
from tests.support.postgres import _run

SOURCE = "sesn-20260112000000-example"
REFERENCE = "/mnt/skills/video/references/experience/timing.md"
VERSIONS = [{"name": "video", "skill_id": "skill-video", "version": 7}]


def _call(event_id, tool, args):
    return {"id": event_id, "type": "agent.tool_use", "name": tool, "input": args}


def _result(event_id, call_id, *, at="2026-01-12T16:01:00Z", **extra):
    return {"id": event_id, "type": "agent.tool_result", "tool_use_id": call_id,
            "processed_at": at, "content": "# Real Markdown body", **extra}


EVENTS = [
    _call("load", "skill", {"name": "video"}),
    _result("loaded", "load", at="2026-01-12T15:59:00Z"),
    _result("duplicate-receipt", "load", at="2026-01-12T15:59:00Z"),
    _call("read", "bash", {"command": f"sed -n '1,100p' {REFERENCE}"}),
    _result("read-ok", "read"),
    _call("retry", "read_file", {"path": REFERENCE}),
    _result("read-failed", "retry", is_error=True),
    _call("searched", "grep", {"path": REFERENCE}),
    _result("grep-ok", "searched"),
    _call("nested-load", "read_file", {"path": "/mnt/skills/video/SKILL.md"}),
    _result("nested-loaded", "nested-load"),
]


def test_usage_only_counts_distinct_successful_calls_and_body_reads():
    result = usage_receipts(EVENTS + EVENTS, VERSIONS)
    assert [(r[0], r[2], r[5], r[6]) for r in result] == [
        ("load", "skill", "video", 7), ("read", "experience", "timing", 7),
    ]


@pytest.mark.postgres
def test_home_statistics_reconcile_with_details_and_isolate_tenants(pg_env):
    services = build_services(role="api", tx=pg_env.tx)
    schema = pg_env.schema
    payload = json.dumps(EVENTS).encode()
    digest = hashlib.sha256(payload).hexdigest()
    ref = f"ma/events/{digest}"

    async def archive(conn, tenant, archive_id, source, *, at, extra=None, decision="valuable"):
        projection = {"ma_parent_session_id": source, "ma_connection_id": "ma-one", "title": archive_id,
                      "available_skill_versions": VERSIONS, "raw_events": {"object_ref": ref, "sha256": digest},
                      **(extra or {})}
        await conn.execute(f"""
            INSERT INTO {schema}.sessions
                (tenant_id,session_id,business_time,ingested_at,meta,decision,content_hash,content_ref)
            VALUES ($1,$2,$3,$4,$5,$6,$2,'data')
        """, tenant, archive_id, datetime.fromisoformat(at), datetime.fromisoformat("2026-01-15T07:00:00Z"),
            json.dumps(projection), decision)

    async def seed(conn):
        await PostgresObjectStore(pg_env.tx, "alpha").put(conn, ref, payload)
        await archive(conn, "alpha", "original", SOURCE, at="2026-01-12T14:00:00Z")
        await archive(conn, "alpha", "re-pull", SOURCE, at="2026-01-13T15:17:00Z")
        # A received record without verified raw input must not create usage.
        await archive(conn, "alpha", "pending", "pending-session", at="2026-01-13T15:17:00Z",
                      extra={"raw_events": None})
        await archive(conn, "alpha", "skipped", "skipped-session", at="2026-01-13T15:17:00Z",
                      extra={"raw_events": None}, decision="skipped")
        await archive(conn, "alpha", "no-output", "no-output-session", at="2026-01-13T15:17:00Z",
                      extra={"raw_events": None})
        await archive(conn, "alpha", "replay", "replay-session", at="2026-01-12T14:02:00Z",
                      extra={"title": "TE-Replay：test"})
        await archive(conn, "alpha", "test-archive", "internal-test", at="2026-01-12T14:02:00Z")
        await conn.execute(f"""
            INSERT INTO {schema}.ma_connections (tenant_id,connection_id,target_fingerprint)
            VALUES ('alpha','ma-one','ma-one-target')
        """)
        await conn.execute(f"""
            INSERT INTO {schema}.ma_session_cursors (tenant_id,connection_id,session_id,record)
            VALUES ('alpha','ma-one','collected','{{"business_time":"2026-01-13T13:00:00Z","title":"还没归档"}}'),
                   ('alpha','ma-one','internal-test',
                    '{{"business_time":"2026-01-12T14:02:00Z","purpose":"internal_test"}}')
        """)
        for job, kind, input_data in (
            ("evolve", "skill.evolve", {}),
            ("distill", "skill.experience", {"sources": [{"session_id": "re-pull"}]}),
            ("no-notes", "skill.experience", {"sources": [{"session_id": "no-output"}]}),
        ):
            await conn.execute(f"""
                INSERT INTO {schema}.skill_commands
                    (tenant_id,command_id,kind,request_hash,payload_hash,payload)
                VALUES ('alpha',$1,$2,'req','body',$3)
            """, job, kind, json.dumps(input_data))
        await conn.execute(f"""
            UPDATE {schema}.skill_commands SET finished_at=now(),result='{{"status":"no_new_experience"}}'
            WHERE command_id='no-notes'
        """)
        for key, result in (("__inputs__", {}), ("video", {"action": "candidate_created"})):
            await conn.execute(f"""
                INSERT INTO {schema}.skill_evolution_branches
                    (tenant_id,command_id,branch_key,session_ids,result)
                VALUES ('alpha','evolve',$1,ARRAY['original'],$2)
            """, key, json.dumps(result))
        await conn.execute(f"""
            INSERT INTO {schema}.skill_candidates
                (tenant_id,candidate_id,skill_name,status,published_version,created_at,decided_at,detail)
            VALUES ('alpha','candidate','video','published',8,'2026-01-13T03:00:00Z',
                    '2026-01-14T03:00:00Z','{{"baseline_identity":{{"connection_id":"ma-one"}}}}')
        """)
        await conn.execute(f"""
            INSERT INTO {schema}.skill_experience_topic_changes
                (tenant_id,candidate_id,candidate_revision,path,source_session_ids,changed_at)
            VALUES ('alpha','candidate',1,'references/experience/topic.md',ARRAY['original'],'2026-01-13T03:00:00Z'),
                   ('alpha','candidate',2,'references/experience/topic.md',ARRAY['original'],'2026-01-13T04:00:00Z')
        """)

    async def seed_beta(conn):
        await archive(conn, "beta", "hidden", SOURCE, at="2026-01-12T15:00:00Z", extra={"raw_events": None})

    _run(pg_env, "alpha", seed)
    _run(pg_env, "beta", seed_beta)
    for _ in range(2):
        pg_env.tx.pool.run(index_archives(services, tenant_id="alpha"))

    async def authorize(request, _services):
        request.state.console_user = {"tenant_id": "alpha",
                                      "capabilities": ["tenant.manage"] if request.headers.get("X-Admin") else []}

    client = TestClient(create_app(
        services=services, tenant_resolver=lambda request: TenantContext("alpha"), authorizer=authorize,
    ))
    base = "/api/workbench/statistics"
    dates = {"start": "2026-01-12", "end": "2026-01-14", "connection": "ma-one"}
    denied = client.get(base, params=dates)
    assert denied.status_code == 403, denied.text
    headers = {"X-Admin": "yes"}
    response = client.get(base, params=dates, headers=headers)
    assert response.status_code == 200, response.text
    overview = response.json()
    assert overview["session_totals"] == {
        "total": 5, "skill": 1, "experience": 2, "retained": 1, "no_output": 1, "unverified_output": 0,
    }
    assert overview["days"][0]["sessions"]["groups"]["both"] == 1
    assert overview["days"][1]["sessions"]["groups"]["unknown"] == 3
    assert overview["days"][1]["sessions"]["groups"]["neither"] == 1
    assert overview["days"][2]["sessions"] is None
    assert overview["usage_totals"]["skill"] == {"events": 1, "sessions": 1}
    assert overview["days"][1]["usage"] == {"experience": {"events": 1, "sessions": 1}}
    assert overview["output_totals"] == {"candidate": 1, "experience": 1, "published": 1}
    first_day = client.get(base, params={**dates, "end": "2026-01-12"}, headers=headers)
    assert first_day.status_code == 200, first_day.text
    assert first_day.json()["days"][0]["sessions"]["groups"]["both"] == 1

    def detail(view, metric, **extra):
        response = client.get(f"{base}/details", params={**dates, "view": view, "metric": metric, **extra},
                              headers=headers)
        assert response.status_code == 200, response.text
        return response.json()["items"]

    assert detail("sessions", "both", day="2026-01-12")[0]["source_id"] == SOURCE
    assert any(row["source_id"] == "collected" and row["session_id"] is None for row in detail("sessions", "unknown"))
    assert detail("sessions", "neither")[0]["session_id"] == "skipped"
    assert detail("sessions", "no_output")[0]["experience_outcome"] == "no_new_experience"
    assert detail("usage", "experience", day="2026-01-13")[0]["receipt_id"] == "read-ok"
    assert detail("ranking", "skill", day="2026-01-12")[0]["events"] == 1
    assert detail("outputs", "experience")[0]["label"] == "topic"
    assert detail("outputs", "published")[0]["version"] == 8


@pytest.mark.postgres
def test_skill_ranking_merges_names_before_pagination_and_keeps_their_evidence(pg_env):
    schema = pg_env.schema
    events = [
        ("ma-one", "shared", "first", "skill", "video-old", "video", "video", 12),
        ("ma-one", "shared", "second", "skill", "video-new", "video", "video", 12),
        ("ma-two", "shared", "first", "skill", "video-fork", "video", "video", 12),
        ("ma-two", "shared", "later", "skill", "video-fork", "video", "video", 13),
        ("ma-one", "shared", "other", "skill", "edit-id", "edit", "edit", 12),
        ("ma-one", "shared", "read", "experience", "shared-doc", "video", "timing", 12),
        ("ma-two", "shared", "read", "experience", "shared-doc", "video", "timing", 12),
    ]

    async def seed(conn):
        for connection in ("ma-one", "ma-two"):
            await conn.execute(f"""
                INSERT INTO {schema}.sessions (tenant_id,session_id,meta)
                VALUES ('alpha',$1,$2)
            """, connection, json.dumps({"ma_connection_id": connection, "ma_parent_session_id": "shared"}))
        await conn.executemany(f"""
            INSERT INTO {schema}.workbench_usage_events
                (tenant_id,connection_id,source_key,source_session_id,event_id,receipt_id,kind,
                 asset_key,skill_name,label,occurred_at)
            VALUES ('alpha',$1,$2,$3,$4,$4,$5,$6,$7,$8,$9)
        """, [(conn_id, f"{conn_id}:{source}", source, event, kind, asset, name, label,
               datetime.fromisoformat(f"2026-01-{day}T03:00:00Z"))
              for conn_id, source, event, kind, asset, name, label, day in events])

    _run(pg_env, "alpha", seed)

    async def authorize(request, _services):
        request.state.console_user = {"tenant_id": "alpha", "capabilities": ["tenant.manage"]}

    with TestClient(create_app(
        services=build_services(role="api", tx=pg_env.tx),
        tenant_resolver=lambda request: TenantContext("alpha"), authorizer=authorize,
    )) as client:
        def detail(view="ranking", metric="skill", **extra):
            result = client.get("/api/workbench/statistics/details", params={
                "start": "2026-01-12", "end": "2026-01-13", "view": view, "metric": metric, **extra,
            })
            assert result.status_code == 200, result.text
            return result.json()

        for order in ("events", "sessions"):
            first = detail(order=order, limit=1)
            assert first["has_more"] is True
            assert first["items"] == [{
                "asset_key": "video", "connection_id": None, "source_count": 2, "label": "video",
                "skill_name": "video", "events": 4, "sessions": 2,
            }]
            second = detail(order=order, limit=1, offset=1)
            assert second["has_more"] is False
            assert [row["label"] for row in second["items"]] == ["edit"]

        assert detail(day="2026-01-12")["items"][0]["events"] == 3
        scoped = detail(connection="ma-one")["items"][0]
        assert (scoped["events"], scoped["sessions"], scoped["connection_id"]) == (2, 1, "ma-one")
        evidence = detail("usage", asset="video", day="2026-01-12")
        assert [(row["connection_id"], row["event_id"]) for row in evidence["items"]] == [
            ("ma-one", "first"), ("ma-one", "second"), ("ma-two", "first"),
        ]
        assert evidence["trend"] == [
            {"day": "2026-01-12", "events": 3, "sessions": 2},
            {"day": "2026-01-13", "events": 1, "sessions": 1},
        ]
        assert len(detail("usage", asset="video", connection="ma-one")["items"]) == 2
        assert [row["connection_id"] for row in detail(metric="experience")["items"]] == ["ma-one", "ma-two"]
        assert len(detail("usage", "experience", asset="shared-doc", asset_connection="ma-one")["items"]) == 1


@pytest.mark.postgres
def test_experience_outputs_recover_dated_revision_diffs_without_double_counting(pg_env):
    schema = pg_env.schema
    prefix = "references/experience/"

    def change(name, status):
        return {"path": f"{prefix}{name}.md", "status": status}

    def diff(*files, added=None, full_count=None, tree="new-tree"):
        data = {"after_tree_sha256": tree, "files": list(files),
                "file_count": len(files) if full_count is None else full_count}
        if added is not None:
            data["brief_evidence"] = {"added_experiences": [
                {"path": f"{prefix}{name}.md", "sha256": "new-content"} for name in added
            ]}
        return data

    async def seed(conn):
        for candidate, connection, created in (
            ("older", "ma-one", "2026-01-10T03:00:00Z"),
            ("legacy", "ma-one", "2026-01-12T00:00:00Z"),
            ("isolated", "ma-two", "2026-01-12T00:00:00Z"),
        ):
            await conn.execute(f"""
                INSERT INTO {schema}.skill_candidates (tenant_id,candidate_id,skill_name,status,created_at,detail)
                VALUES ('alpha',$1,$1,'published',$2,$3)
            """, candidate, datetime.fromisoformat(created),
                json.dumps({"baseline_identity": {"connection_id": connection}}))
        for candidate, revision, kind, at, previous, base in (
            ("older", 2, "revised", "2026-01-12T15:50:00Z",
             diff(change("topic", "modified"), change("new-name", "added"), change("old-name", "deleted"),
                  added=["beyond-preview"], full_count=22), None),
            ("older", 3, "revised", "2026-01-12T15:55:00Z",
             diff(change("topic", "modified")), diff(change("cumulative", "modified"))),
            ("older", 4, "revised", "2026-01-12T15:59:00Z", None, diff(change("unproven", "modified"))),
            ("older", 5, "revised", "2026-01-12T16:00:00Z",
             diff(change("topic", "modified"), change("ledger-wins", "modified")), None),
            ("older", 6, "revised", "2026-01-13T03:00:00Z",
             diff(change("wrong-tree", "modified"), tree="old-tree"), None),
            ("legacy", 1, "created", "2026-01-12T03:00:00Z", None,
             diff(change("legacy-addition", "added"))),
            ("isolated", 1, "created", "2026-01-12T03:00:00Z", None, diff(change("other-source", "added"))),
        ):
            await conn.execute(f"""
                INSERT INTO {schema}.skill_candidate_events
                    (tenant_id,candidate_id,seq,revision,kind,created_at,detail)
                VALUES ('alpha',$1,$2,$2,$3,$4,$5)
            """, candidate, revision, kind, datetime.fromisoformat(at), json.dumps({
                "tree_sha256": "new-tree", "previous_revision_changes": previous, "prompt_changes": base,
            }))
        await conn.execute(f"""
            INSERT INTO {schema}.skill_experience_topic_changes
                (tenant_id,candidate_id,candidate_revision,path,source_session_ids,changed_at)
            VALUES ('alpha','older',5,$1,ARRAY[]::text[],'2026-01-12T16:01:00Z')
        """, f"{prefix}topic.md")

    _run(pg_env, "alpha", seed)

    async def authorize(request, _services):
        request.state.console_user = {"tenant_id": "alpha", "capabilities": ["tenant.manage"]}

    with TestClient(create_app(
        services=build_services(role="api", tx=pg_env.tx),
        tenant_resolver=lambda request: TenantContext("alpha"), authorizer=authorize,
    )) as client:
        base = "/api/workbench/statistics"
        dates = {"start": "2026-01-12", "end": "2026-01-13", "connection": "ma-one"}
        stats = client.get(base, params=dates)
        assert stats.status_code == 200, stats.text
        assert stats.json()["output_totals"]["experience"] == 4
        assert [row["outputs"]["experience"] for row in stats.json()["days"]] == [3, 1]

        for day, expected in (
            ("2026-01-12", {"topic", "beyond-preview", "legacy-addition"}), ("2026-01-13", {"topic"}),
        ):
            res = client.get(f"{base}/details", params={**dates, "view": "outputs", "metric": "experience", "day": day})
            assert res.status_code == 200, res.text
            rows = res.json()["items"]
            assert len(rows) == len(expected)
            assert {row["label"] for row in rows} == expected
            assert all(row["topic_path"] == f"{prefix}{row['label']}.md" for row in rows)
        assert client.get(base, params={**dates, "connection": "ma-two"}).json()["output_totals"]["experience"] == 1
        empty = client.get(base, params={**dates, "start": "2026-01-14", "end": "2026-01-14"})
        assert empty.json()["output_totals"]["experience"] is None
        assert empty.json()["days"][0]["outputs"]["experience"] is None


@pytest.mark.postgres
def test_workbench_recovers_only_attributed_historical_changes(pg_env):
    schema = pg_env.schema
    services = build_services(role="api", tx=pg_env.tx)
    path = "references/experience/topic.md"
    unchanged_path = "references/experience/unchanged.md"
    ids = ("old-auto", "old-manual", "only-batch", "unchanged", "no-receipt", "other-path", "already-covered")

    def note(session):
        return {"markdown": f'\n# 历史经验 "{session}"\n示例\\代码\n', "sources": [{"session_id": session, "turn": 1}]}

    def receipt(status, paths):
        return {"status": status, "candidate_id": "historical",
                "incorporated": {skill_digest(note(s)["markdown"].strip()): p for s, p in paths.items()}}

    async def seed(conn):
        await conn.executemany(f"""
            INSERT INTO {schema}.sessions (tenant_id,session_id,business_time)
            VALUES ('alpha',$1,'2026-01-12T14:00:00Z')
        """, [(sid,) for sid in ids])
        detail = {
            "experience_batch": {"sources": [
                {"path": path, "sources": [{"session_id": sid} for sid in ("old-auto", "old-manual", "no-receipt",
                                                                         "already-covered")]},
                {"path": unchanged_path, "sources": [{"session_id": "unchanged"}, {"session_id": "other-path"}]},
            ]},
            "bundle_diff": {"files": [
                {"path": path, "status": "modified", "old_sha256": "a", "new_sha256": "b"},
                {"path": unchanged_path, "status": "unchanged", "old_sha256": "c", "new_sha256": "c"},
            ]},
        }
        await conn.execute(f"""
            INSERT INTO {schema}.skill_candidates (tenant_id,candidate_id,skill_name,status,detail)
            VALUES ('alpha','historical','video','published',$1)
        """, json.dumps(detail))
        auto_ids = [sid for sid in ids if sid not in ("old-manual", "already-covered")]
        for command, inputs, result in (
            ("automatic", auto_ids, {"status": "completed"}),
            ("manual", ["old-manual"], {
                **receipt("candidate_created", {"old-manual": path}), "notes": [note("old-manual")],
            }),
            ("already", ["already-covered"], {
                **receipt("already_staged", {"already-covered": path}), "notes": [note("already-covered")],
            }),
        ):
            await conn.execute(f"""
                INSERT INTO {schema}.skill_commands (
                    tenant_id,command_id,kind,request_hash,payload_hash,payload,result,finished_at
                ) VALUES ('alpha',$1,'skill.experience','req','body',$2,$3,now())
            """, command, json.dumps({"sources": [{"session_id": sid} for sid in inputs]}), json.dumps(result))
        automatic_receipt = receipt("merged_into_candidate", {
            "old-auto": path, "unchanged": unchanged_path, "other-path": path,
        })
        for key, body in (
            ("__experience__:video", {"notes": [note(sid) for sid in auto_ids if sid != "only-batch"]}),
            ("video", {"experience": automatic_receipt}),
        ):
            await conn.execute(f"""
                INSERT INTO {schema}.skill_evolution_branches
                    (tenant_id,command_id,branch_key,session_ids,result)
                VALUES ('alpha','automatic',$1,$2,$3)
            """, key, auto_ids, json.dumps(body))
    async def add_new_receipt(conn):
        await conn.execute(f"""
            INSERT INTO {schema}.skill_experience_topic_changes
                (tenant_id,candidate_id,candidate_revision,path,source_session_ids,changed_at)
            VALUES ('alpha','historical',1,$1,ARRAY['old-manual'],'2026-01-13T03:00:00Z')
        """, path)

    _run(pg_env, "alpha", seed)

    async def authorize(request, _services):
        request.state.console_user = {"tenant_id": "alpha", "capabilities": ["tenant.manage"]}

    with TestClient(create_app(
        services=services, tenant_resolver=lambda request: TenantContext("alpha"), authorizer=authorize,
    )) as client:
        base = "/api/workbench/statistics"
        dates = {"start": "2026-01-12", "end": "2026-01-12"}
        overview = client.get(base, params=dates)
        assert overview.status_code == 200, overview.text
        assert overview.json()["session_totals"] == {
            "total": 7, "skill": 0, "experience": 7, "retained": 2, "no_output": 0, "unverified_output": 5,
        }
        for metric, expected in (("retained", {"old-auto", "old-manual"}),
                                 ("unverified_output", set(ids) - {"old-auto", "old-manual"})):
            response = client.get(f"{base}/details", params={**dates, "view": "sessions", "metric": metric})
            assert response.status_code == 200, response.text
            assert {item["session_id"] for item in response.json()["items"]} == expected
        _run(pg_env, "alpha", add_new_receipt)
        assert client.get(base, params=dates).json()["session_totals"]["retained"] == 2

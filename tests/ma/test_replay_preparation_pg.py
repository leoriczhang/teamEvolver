"""Source recovery and retries preserve tenant isolation and pinned task bytes."""

import asyncio
import copy
import hashlib
import json
from types import SimpleNamespace

import httpx
import pytest

from session_ingestion.repository import SessionIngestionRepository
from team_ma.replay_preparation import prepare
from team_ma.repository import MARepository
from team_ma.schemas import validate_config
from team_replay.historical import baseline_result
from team_replay.preparation import prepare_cases
from team_replay.repository import ReplayRepository
from teamEvolver.managed_agents import MAClient
from teamEvolver.security import SecretBox, SecretRepository
from teamEvolver.storage.postgres import PostgresObjectStore

pytestmark = pytest.mark.postgres


def test_historical_replay_recovers_usage_through_the_frozen_delivery(pg_env):
    def event(event_id, kind, **fields):
        return {"id": event_id, "type": kind, **fields}

    def reply(prefix, question, answer, input_tokens):
        return [
            event(prefix + "-user", "user.message", content=[{"type": "text", "text": question}]),
            event(prefix + "-tool", "agent.tool_use", name="read"),
            event(prefix + "-child-tool", "agent.mcp_tool_use", session_thread_id="child"),
            event(prefix + "-usage", "span.model_request_end", model_usage={
                **({"input_tokens": input_tokens} if input_tokens is not None else {}),
                "output_tokens": 2, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 1,
            }),
            event(prefix + "-answer", "agent.message", content=[{"type": "text", "text": answer}]),
            event(prefix + "-end", "session.status_idle", stop_reason={"type": "end_turn"}),
        ]

    async def run():
        tenant = "alpha"
        events = [
            *reply("pinned", "@VideoStudio Original task\n![image](img_v3_test)", "Original delivery", 9),
            event("later-running", "session.status_running"),
            *reply("later", "Later revision", "Later delivery", None),
        ]
        runtime = {"type": "managed-agents", "connection_id": "one"}
        archive = {
            "session_id": "source-id", "runtime": runtime, "runtime_context": {"source_session_id": "native-id"},
            "meta": {"raw_events": {"object_ref": "events"}, "ma_end_event_id": "later-end"},
            "metrics": {"total_tokens": 99999, "tool_call_count": 99},
        }
        async with pg_env.tx.tenant_tx(tenant) as conn:
            store = PostgresObjectStore(pg_env.tx, tenant)
            await store.put(conn, "source", json.dumps({"session": archive}).encode())
            await store.put(conn, "events", json.dumps(events).encode())
            await SessionIngestionRepository(pg_env.tx).write_session(
                conn, tenant_id=tenant, session_id="source-id", content_ref="source",
            )
        case = {"case_id": "case", "provenance": {
            "session_id": "source-id", "native_session_id": "native-id", "baseline_mode": "original_session",
            "final_reply_turn": 1, "source_runtime": runtime, "session_snapshot": {"turns": [
                {"prompt_text": "Original task", "response_text": "Original delivery"},
                {"prompt_text": "Later revision", "response_text": "Later delivery"},
            ]},
        }}
        services = SimpleNamespace(tx=pg_env.tx)
        task = SimpleNamespace(tenant_id=tenant)

        async def baseline():
            result = await prepare(services, task, [case], records={"case": {"frozen": True}})
            assert not result["ma_errors"]
            fixed, = result["cases"]
            assert "baseline_metrics" not in case["provenance"], "Accepted case input must not be mutated"
            return fixed["provenance"]["baseline_metrics"], baseline_result(fixed)

        usage, side = await baseline()
        assert usage == {"values": {"total_tokens": 12, "tool_call_count": 2}, "end_event_id": "pinned-end",
                         "missing": {}}
        assert side["total_tokens"] == 12 and side["tool_call_count"] == 2 and side["interaction_turns"] == 1
        case["provenance"]["final_reply_turn"] = 2
        usage, side = await baseline()
        assert usage["end_event_id"] == "later-end" and side["tool_call_count"] == 4
        assert "total_tokens" not in side and side["metrics_missing"] == {
            "total_tokens": "original_model_usage_incomplete",
        }
        case["provenance"]["session_snapshot"]["turns"][1]["response_text"] = "Unrelated reply"
        assert (await baseline())[0]["values"] == {}
        task.tenant_id = "beta"
        usage, _ = await baseline()
        assert usage["missing"]["tool_call_count"] == "original_archive_unavailable"

    asyncio.run(run())


def test_recovery_uses_archived_boundary_and_records_verified_bytes(pg_env):
    raw = b"pinned video"
    native_calls = []

    def respond(request):
        native_calls.append(str(request.url.path))
        if request.url.host == "media.example":
            assert "authorization" not in request.headers
            return httpx.Response(200, content=raw)
        assert request.url.path.endswith("/sessions/native")
        return httpx.Response(200, json={"id": "native", "resources": []})

    async def run():
        secrets = SecretRepository(pg_env.tx, SecretBox("test"))
        runtime = {"type": "managed-agents", "connection_id": "one", "connection_revision": 1,
                   "agent_graph": {"entry_agent_id": "root", "agents": {"root": {"id": "root", "version": 1}}},
                   "environment": {"id": "env", "config": {"type": "cloud"}}, "vault_ids": [],
                   "materials_missing": [{"reason": "URL unsupported"}]}
        events = [{"type": "user.message", "content": [
            {"type": "video", "source": {"type": "url", "url": "https://media.example/a.mp4", "fps": 1}},
        ]}]
        async with pg_env.tx.tenant_tx("alpha") as conn:
            secret = await secrets.store(conn, tenant_id="alpha", plaintext="token")
            await MARepository(pg_env.tx).save(conn, tenant_id="alpha", connection_id="one",
                config=validate_config({"display_name": "Replay", "entry_agent_id": "root", "environment_id": "env",
                                        "ma_secret_ref": secret.ref, "tenant_token_ref": "unused"}))
            source = {"runtime": runtime, "runtime_context": {"source_session_id": "native"},
                      "meta": {"raw_events": {"object_ref": "events"}}}
            store = PostgresObjectStore(pg_env.tx, "alpha")
            await store.put(conn, "source", json.dumps({"session": source}).encode())
            await store.put(conn, "events", json.dumps(events).encode())
            await SessionIngestionRepository(pg_env.tx).write_session(
                conn, tenant_id="alpha", session_id="same-id", content_ref="source")
        services = SimpleNamespace(tx=pg_env.tx, extras={
            "secret_repo": secrets,
            "ma_client_factory": lambda url, key: MAClient(url, key, transport=httpx.MockTransport(respond)),
        })
        case = {"case_id": "case", "query": "Read this video", "materials": [],
                "provenance": {"session_id": "same-id", "source_runtime": runtime}}
        before = copy.deepcopy(case)
        value = await prepare(services, SimpleNamespace(tenant_id="alpha"), [case], "new-skill")
        assert not value["ma_errors"]
        assert value["cases"][0]["materials"][0]["sha256"] == hashlib.sha256(raw).hexdigest()
        assert value["cases"][0]["materials"][0]["input_type"] == "video"
        assert value["ma_records"]["case"]["skill_bindings"]["new-skill"]["agents"] == ["root"]
        assert case == before
        assert not any("events" in path for path in native_calls), "Historical inputs must not include later messages"
        cross = await prepare(services, SimpleNamespace(tenant_id="beta"), [case], "new-skill")
        assert cross["ma_errors"] and not cross["ma_records"]

    asyncio.run(run())


def test_preparation_checkpoint_is_immutable_and_tenant_scoped(pg_env):
    calls = []

    async def require_current(*args):
        return None

    async def hook(task, cases, name, *, records, skill_policy):
        calls.append((task.tenant_id, skill_policy))
        return {"cases": cases, "ma_records": {"case": {"live_skill_versions": {"native": 8}}},
                "ma_errors": {}, "recoveries": [{"owner": task.tenant_id}]}

    async def run():
        services = SimpleNamespace(tx=pg_env.tx, tasks=SimpleNamespace(require_current=require_current),
                                   extras={"ma_prepare_replay": hook})
        for tenant in ("alpha", "beta"):
            task = SimpleNamespace(task_id="same-id", tenant_id=tenant, payload_hash="fixed")
            first = await prepare_cases(task, services, [{"case_id": tenant}], skill_policy={"core": {"version": 8}})
            second = await prepare_cases(task, services, [{"case_id": "changed"}],
                                         skill_policy={"core": {"version": 9}})
            assert second == first and second["cases"] == [{"case_id": tenant}]
            assert second["ma_records"]["case"]["live_skill_versions"]["native"] == 8
            async with pg_env.tx.tenant_tx(tenant) as conn:
                with pytest.raises(ValueError, match="input hash"):
                    await ReplayRepository(pg_env.tx).preparation(conn, tenant, task.task_id, "different")
        assert calls == [("alpha", {"core": {"version": 8}}), ("beta", {"core": {"version": 8}})]

    asyncio.run(run())


def test_self_contained_case_recovers_snapshot_without_attaching_source_materials(monkeypatch):
    from team_ma import replay_preparation
    from team_replay import input_contract

    async def resolve(*args):
        return {"mode": "self_contained", "evidence_quote": "视频字节不可用", "source": "model"}

    async def model(*args):
        return object()

    async def recover(services, task, case, runtime):
        assert runtime["materials_missing"] == []
        # This path must restore only the configuration, not excluded attachments.
        return {"runtime": {**runtime, "snapshot_missing": False}, "materials": [],
                "evidence": {"kind": "source_snapshot_recovery"}}

    async def freeze(*args):
        return {"case": {"frozen": True}}

    monkeypatch.setattr(input_contract, "resolve", resolve)
    monkeypatch.setattr(replay_preparation, "recover_source", recover)
    monkeypatch.setattr(replay_preparation, "freeze", freeze)
    case = {"case_id": "case", "query": "视频字节不可用", "checks": [], "materials": [],
            "provenance": {"synthesis_mode": "cross_session", "source_runtime": {
                "type": "managed-agents", "snapshot_missing": True, "materials_missing": ["missing"],
            }}}
    services = SimpleNamespace(extras={"replay_input_model": model})
    result = asyncio.run(prepare(services, SimpleNamespace(tenant_id="alpha"), [case]))
    assert not result["cases"][0]["materials"]


def test_snapshot_only_recovery_never_downloads_later_native_resources(pg_env, monkeypatch):
    import team_ma.replay_preparation as module

    def respond(request):
        assert request.url.path.endswith("/sessions/native")
        return httpx.Response(200, json={"id": "native", "resources": [
            {"type": "file", "file_id": "later-unrelated-file"},
        ]})

    async def snapshot(*args):
        return {"snapshot_missing": False}

    async def unexpected(*args):
        raise AssertionError("Snapshot repair must not collect materials")

    monkeypatch.setattr(module, "runtime_snapshot", snapshot)
    monkeypatch.setattr(module, "materials", unexpected)

    async def run():
        secrets = SecretRepository(pg_env.tx, SecretBox("test"))
        async with pg_env.tx.tenant_tx("alpha") as conn:
            secret = await secrets.store(conn, tenant_id="alpha", plaintext="token")
            await MARepository(pg_env.tx).save(conn, tenant_id="alpha", connection_id="one",
                config=validate_config({"display_name": "Replay", "entry_agent_id": "root", "environment_id": "env",
                                        "ma_secret_ref": secret.ref, "tenant_token_ref": "unused"}))
            source = {"runtime": {"connection_id": "one"}, "runtime_context": {"source_session_id": "native"}}
            await PostgresObjectStore(pg_env.tx, "alpha").put(
                conn, "source", json.dumps({"session": source}).encode())
            await SessionIngestionRepository(pg_env.tx).write_session(
                conn, tenant_id="alpha", session_id="source", content_ref="source")
        services = SimpleNamespace(tx=pg_env.tx, extras={
            "secret_repo": secrets,
            "ma_client_factory": lambda url, key: MAClient(url, key, transport=httpx.MockTransport(respond)),
        })
        result = await module.recover_source(
            services, SimpleNamespace(tenant_id="alpha"),
            {"provenance": {"session_id": "source"}, "materials": []},
            {"connection_id": "one", "snapshot_missing": True, "materials_missing": []})
        assert result["materials"] == [] and not result["runtime"]["snapshot_missing"]
    asyncio.run(run())

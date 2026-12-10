"""Injected MA Replay capabilities; the Replay Adapter does not import this implementation."""

import copy
import json
import re

from session_ingestion.queries import SessionQueries
from teamEvolver.managed_agents import MAClient
from teamEvolver.managed_agents.events import tag_values
from teamEvolver.storage.artifacts import ArtifactStore
from teamEvolver.storage.postgres import PostgresObjectStore

from .discovery import replay_capability
from .effects import Effects
from .recovery import delete_owned, recover_owned
from .repository import MARepository
from .runtime_binding import bind_runtime
from .schemas import BYOK_MA_ORIGIN, BYOK_MODEL_URL, BYOK_SECRET_PURPOSE


async def send_replay_message(services, tenant_id, client, record, owner, session_id, content):
    # Selected native models use MA's own binding, never the source endpoint's BYOK.
    refs = {} if record["config"].get("replay_model_id") else record["config"].get("replay_model_secret_refs") or {}
    graph = record["agent_graph"] if refs else {}
    model = (graph["agents"][graph["entry_agent_id"]].get("model") or {}) if graph else {}
    ref = refs.get(model.get("id"))
    kwargs = {}
    if ref:
        expected = {"id": model["id"], "provider": "ark_net",
                    "protocol": "openai_responses", "base_url": BYOK_MODEL_URL}
        if (client.base_url != BYOK_MA_ORIGIN or not re.fullmatch(r"sesn-[a-z0-9-]+", session_id)
                or any(model.get(key) != value for key, value in expected.items())):
            raise ValueError("Replay model BYOK target differs from the allowed MA binding")
        session = await client.request("GET", f"sessions/{session_id}")
        actual = (session.get("agent") or {}).get("model") or {}
        if (session.get("id") != session_id or f"te-replay:{owner}" not in tag_values(session.get("tags"))
                or any(actual.get(key) != value for key, value in expected.items())):
            raise ValueError("Replay model BYOK requires the owned Session and matching model binding")
        async with services.tx.tenant_tx(tenant_id) as conn:
            secrets = services.extras["secret_repo"]
            metadata = await secrets.describe(conn, secret_ref=ref)
            if not metadata or metadata["purpose"] != f'{BYOK_SECRET_PURPOSE}:{model["id"]}':
                raise ValueError("Replay model credential is unavailable in this tenant")
            token = await secrets.resolve(conn, secret_ref=ref)
        if not re.fullmatch(r"[!-~]{1,8192}", token):
            raise ValueError("Invalid replay model credential format")
        kwargs["headers"] = {"X-User-Model-Header-Authorization": "Bearer " + token}
    return await client.request("POST", f"sessions/{session_id}/events",
                                json={"events": [{"type": "user.message", "content": content}]}, **kwargs)


def capabilities(services, tenant_id, task=None):
    source_cache = {}

    async def original_file_id(record, material):
        """Return a transport hint, never an alternative source of input bytes."""
        sid = material.get("source_session_id")
        if not sid:
            return ""
        if sid not in source_cache:
            async with services.tx.tenant_tx(tenant_id) as conn:
                row = await SessionQueries(services.tx).get_session(conn, session_id=sid)
                source = {}
                if row and row.get("content_ref"):
                    try:
                        raw = await PostgresObjectStore(services.tx, tenant_id).get(conn, row["content_ref"])
                    except FileNotFoundError:
                        pass
                    else:
                        decoded = json.loads(raw)
                        source = decoded.get("session", decoded)
                source_cache[sid] = source
        source = source_cache[sid]
        if (source.get("runtime") or {}).get("connection_id") != record["connection_id"]:
            return ""
        matches = {m["original_file_id"] for m in source.get("source_materials") or []
                   if m.get("original_file_id") and m.get("sha256") == material["sha256"]}
        return next(iter(matches)) if len(matches) == 1 else ""

    async def client(record):
        async with services.tx.tenant_tx(tenant_id) as conn:
            secret = await services.extras["secret_repo"].resolve(conn, secret_ref=record["config"]["ma_secret_ref"])
        factory = services.extras.get("ma_client_factory") or MAClient
        return factory(record["config"]["ma_base_url"], secret)

    async def send_message(client, record, owner, session_id, content):
        return await send_replay_message(services, tenant_id, client, record, owner, session_id, content)

    def effects(connection_id, owner_id):
        owner = task.task_id + "/" + owner_id if task else owner_id
        return Effects(services, tenant_id, connection_id, owner, task=task)

    async def save_artifact(name, data, owner_id):
        async with services.tx.tenant_tx(tenant_id) as conn:
            saved = await ArtifactStore(services.tx, tenant_id).save(conn, name, data)
        return {**saved, "owner_id": owner_id}

    async def cleanup(connection_id, owner_id, remote_client):
        repo = MARepository(services.tx)
        async with services.tx.tenant_tx(tenant_id) as conn:
            owner = task.task_id + "/" + owner_id if task else owner_id
            owned = await repo.orphaned_replay_resources(conn, connection_id, owner_id=owner)
        for effect in reversed(owned):
            remote_id = effect["remote_id"]
            if not remote_id:
                try:
                    receipt = await recover_owned(remote_client, effect)
                except Exception:
                    receipt = None
                if receipt:
                    remote_id, effect["receipt"] = receipt["id"], receipt
            async with services.tx.tenant_tx(tenant_id) as conn:
                await repo.confirm_effect(conn, effect["effect_id"], remote_id, effect["receipt"],
                                          status="cleanup_pending")
            try:
                if not remote_id or not await delete_owned(remote_client, effect["kind"], remote_id):
                    continue
            except Exception:
                continue
            async with services.tx.tenant_tx(tenant_id) as conn:
                await repo.confirm_effect(conn, effect["effect_id"], remote_id, effect["receipt"], status="cleaned")
        async with services.tx.tenant_tx(tenant_id) as conn:
            await repo.retire_session_events(conn, connection_id)

    return {"run": services.tx.pool.run, "client": client, "send_message": send_message,
            "effects": effects, "save_artifact": save_artifact,
            "cleanup": cleanup, "runtime_binding": bind_runtime, "replay_capability": replay_capability,
            "original_file_id": original_file_id, "copy": copy.deepcopy}

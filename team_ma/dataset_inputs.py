"""Read immutable source events in the original tenant for dataset synthesis."""

import hashlib
import json

from team_replay.datasets.office_inputs import archived_document_materials
from teamEvolver.managed_agents import MAClient
from teamEvolver.storage.postgres import PostgresObjectStore

from .collection import materials
from .repository import MARepository


async def _archived_events(services, tenant, session):
    receipt = (session.get("meta") or {}).get("raw_events") or {}
    ref, digest = receipt.get("object_ref"), receipt.get("sha256")
    if not digest or ref != f"ma/events/{digest}":
        return []
    async with services.tx.tenant_tx(tenant) as conn:
        try:
            raw = await PostgresObjectStore(services.tx, tenant).get(conn, ref)
        except FileNotFoundError:
            return []
    if hashlib.sha256(raw).hexdigest() != digest:
        return []
    events = json.loads(raw)
    if not isinstance(events, list):
        return []
    return events


async def recover_documents(services, tenant, session, urls):
    if (session.get("runtime") or {}).get("type") != "managed-agents":
        return []
    return archived_document_materials(await _archived_events(services, tenant, session), urls)


async def recover_uploads(services, tenant, session):
    runtime = session.get("runtime") or {}
    if runtime.get("type") != "managed-agents":
        return []
    events = await _archived_events(services, tenant, session)
    if not events:
        return []
    expected = {row.get("file_id") for row in runtime.get("materials_missing") or []
                if isinstance(row, dict) and row.get("file_id")}
    context = session.get("runtime_context") or {}
    resources = [row for row in context.get("resources") or [] if row.get("file_id") in expected]
    async with services.tx.tenant_tx(tenant) as conn:
        row = await MARepository(services.tx).connection(conn, runtime.get("connection_id"))
        if not row or not row["enabled"]:
            return []
        config = row["config"]
        secret = await services.extras["secret_repo"].resolve(conn, secret_ref=config["ma_secret_ref"])
    if not secret:
        return []
    main = [event for event in events if event.get("type") == "user.message"
            and not event.get("session_thread_id")]
    factory = services.extras.get("ma_client_factory") or MAClient
    async with factory(config["ma_base_url"], secret) as client:
        recovered, _ = await materials(client, main, services, tenant, resources)
    return recovered

"""Immutable Session payloads in tenant-scoped PostgreSQL ObjectStore."""
from __future__ import annotations

import hashlib
import json

from teamEvolver.storage.postgres import PostgresObjectStore
from teamEvolver.tenants.registry import current_tenant_id

from .schemas import _json_default, session_payload_hash


class SessionPayloads:
    def __init__(self, tx):
        self.tx = tx

    def _store(self):
        return PostgresObjectStore(self.tx, current_tenant_id())

    def put_payload_json(self, ref, payload_json, session):
        self._put(ref, {"payload": payload_json, "session": session})

    async def put_envelope(self, conn, tenant, ref, payload, session):
        store = PostgresObjectStore(self.tx, tenant)
        raw = json.dumps({"payload": payload.to_json(), "session": session}, ensure_ascii=False,
                         sort_keys=True, default=_json_default).encode()
        await self._put_once(conn, store, ref, raw)

    def get_payload_json(self, ref):
        return self._read(ref)["payload"]

    def get_session(self, ref):
        value = self._read(ref)
        return value["session"]

    def get_evidence_summary(self, key):
        try:
            return self._read(f"evidence-summary/{key}.json")
        except FileNotFoundError:
            return None

    def put_evidence_summary(self, key, document):
        """First valid batch wins; concurrent retries never replace it."""
        raw = json.dumps(document, ensure_ascii=False, sort_keys=True).encode()
        store = self._store()
        ref = store.key(f"evidence-summary/{key}.json")

        async def put(conn):
            row = await conn.fetchrow(
                f"INSERT INTO {store.table}(tenant_id,key,content,content_hash) VALUES($1,$2,$3,$4) "
                "ON CONFLICT(tenant_id,key) DO UPDATE SET key=EXCLUDED.key RETURNING content",
                store.tenant_id, ref, raw, hashlib.sha256(raw).hexdigest(),
            )
            return json.loads(bytes(row["content"]))

        return self.tx.run_tenant_tx(store.tenant_id, put)

    def put_session(self, ingestion_id, session, *, stage):
        digest = session_payload_hash(session)
        identity = hashlib.sha256(ingestion_id.encode()).hexdigest()
        ref = f"session/{identity}/{stage}/{digest}.json"
        self._put(ref, {"session": session})
        return ref, digest

    def replace_payload_session(self, ref, session):
        """Rewrite an accepted raw payload session in place after security redaction."""
        document = self._read(ref)
        if not isinstance(document, dict):
            raise ValueError("Session payload document is invalid")
        document["session"] = session
        raw = json.dumps(document, ensure_ascii=False, sort_keys=True, default=_json_default).encode()
        store = self._store()

        async def replace(conn):
            updated = await conn.fetchval(
                f"UPDATE {store.table} SET content=$3, content_hash=$4, updated_at=now() "
                "WHERE tenant_id=$1 AND key=$2 RETURNING key",
                store.tenant_id, store.key(ref), raw, hashlib.sha256(raw).hexdigest(),
            )
            if updated is None:
                raise FileNotFoundError(ref)

        self.tx.run_tenant_tx(store.tenant_id, replace)
        return session_payload_hash(session)

    def _read(self, ref):
        return json.loads(self._store().get_object(ref).read())

    def _put(self, ref, document):
        raw = json.dumps(document, ensure_ascii=False, sort_keys=True, default=_json_default).encode()
        store = self._store()
        def put(conn):
            return self._put_once(conn, store, ref, raw)
        self.tx.run_tenant_tx(store.tenant_id, put)

    async def _put_once(self, conn, store, ref, raw):
        row = await conn.fetchrow(
            f"INSERT INTO {store.table}(tenant_id,key,content,content_hash) VALUES($1,$2,$3,$4) "
            "ON CONFLICT(tenant_id,key) DO UPDATE SET key=EXCLUDED.key RETURNING content",
            store.tenant_id, store.key(ref), raw, hashlib.sha256(raw).hexdigest(),
        )
        if bytes(row["content"]) != raw:
            raise ValueError("Session payload is immutable")

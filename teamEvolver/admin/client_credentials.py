"""Revocable credentials for a developer's TE client, not console sessions."""

import hashlib
import re
import uuid

CLIENT_PREFIX = "tevc_"
CLIENT_TOKEN = re.compile(r"tevc_[A-Za-z0-9_-]{43}")
TOKEN_HASH = re.compile(r"[0-9a-f]{64}")
CLIENT_PERMISSIONS = {
    ("POST", "/internal/agents/users/register"),
    ("POST", "/ingest_session"),
    ("GET", "/sync/skills"),
    ("GET", "/api/session-intake/push-status"),
    ("GET", "/internal/agents/context/describe"),
    ("GET", "/internal/agents/context/skills"),
    ("POST", "/internal/agents/context/resolve"),
    ("POST", "/internal/agents/context/read"),
    ("POST", "/internal/agents/context/remember"),
    ("POST", "/internal/agents/context/forget"),
}


class ClientCredentialRepository:
    def __init__(self, tx):
        self.tx = tx
        self.schema = tx.pool.schema
        self.table = f"{self.schema}.client_credentials"

    async def resolve(self, tenant_id, token):
        if not CLIENT_TOKEN.fullmatch(token):
            return None
        async with self.tx.tenant_tx(tenant_id) as conn:
            return await conn.fetchval(
                f"SELECT c.user_id FROM {self.table} c JOIN {self.schema}.console_users u ON u.id=c.user_id "
                f"LEFT JOIN {self.schema}.tenant_memberships m ON m.user_id=c.user_id AND m.tenant_id=c.tenant_id "
                "WHERE c.tenant_id=$1 AND c.token_hash=$2 AND (c.expires_at IS NULL OR c.expires_at>now()) "
                "AND coalesce(u.record::jsonb->>'status','active')='active' "
                "AND (m.record::jsonb->>'status'='active' OR u.record::jsonb->>'platform_role'='platform_admin')",
                tenant_id, hashlib.sha256(token.encode("ascii")).hexdigest(),
            )

    async def issue(self, tenant_id, user_id, label, token_hash, days: int | None):
        async with self.tx.tenant_tx(tenant_id) as conn:
            return dict(await conn.fetchrow(
                f"INSERT INTO {self.table}(tenant_id,credential_id,user_id,label,token_hash,expires_at) "
                "VALUES($1,$2,$3,$4,$5,CASE WHEN $6::int IS NOT NULL THEN now()+make_interval(days => $6) END) "
                "RETURNING credential_id,label,created_at,expires_at",
                tenant_id, uuid.uuid4().hex, user_id, label, token_hash, days,
            ))

    async def list(self, tenant_id, user_id):
        async with self.tx.tenant_tx(tenant_id) as conn:
            rows = await conn.fetch(f"SELECT credential_id,label,created_at,expires_at FROM {self.table} "
                                    "WHERE tenant_id=$1 AND user_id=$2 ORDER BY created_at DESC", tenant_id, user_id)
        return [dict(row) for row in rows]

    async def revoke(self, tenant_id, user_id, credential_id):
        async with self.tx.tenant_tx(tenant_id) as conn:
            return await conn.fetchval(f"DELETE FROM {self.table} WHERE tenant_id=$1 AND user_id=$2 "
                                       "AND credential_id=$3 RETURNING credential_id",
                                       tenant_id, user_id, credential_id)

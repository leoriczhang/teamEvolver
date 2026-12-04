"""Move historical Replay media to CAS without running Agents or changing verdicts.

Run with the normal TE bootstrap environment:
  python scripts/migrate_replay_media.py --tenant TENANT [--apply] --report PATH
Schema migrations must already be applied. Default mode only reports counts.
"""
from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
import json
from pathlib import Path

from teamEvolver.bootstrap import load_bootstrap
from teamEvolver.database import get_database_pool
from teamEvolver.database.transaction import TransactionManager
from teamEvolver.storage.artifacts import ArtifactStore
from teamEvolver.storage.json_snapshots import canonical
from teamEvolver.storage.postgres import PostgresObjectStore

RESULTS = [
    *((f"{domain}_replay_cases", ("run_id", "case_id"), "result", True)
      for domain in ("skill", "memory", "dataset")),
    *((f"{domain}_replay_runs", ("run_id",), "result", False) for domain in ("skill", "memory", "dataset")),
    ("skill_candidates", ("candidate_id",), "evaluation", False),
    ("skill_commands", ("command_id",), "result", False),
]


async def rewrite_result(conn, tx, tenant_id, spec, identity):
    """One row, its lossless compressed backup and all visuals commit together."""
    table, keys, column, hashed = spec
    if spec not in RESULTS:
        raise ValueError("Unknown result table")
    where = " AND ".join(f"{key}=${index + 2}" for index, key in enumerate(keys))
    row = await conn.fetchrow(
        f"SELECT {column}" + (",result_hash" if hashed else "") +
        f" FROM {tx.pool.schema}.{table} WHERE tenant_id=$1 AND {where} FOR UPDATE",
        tenant_id, *identity,
    )
    if row is None or row[column] is None:
        return None
    original = json.loads(row[column]) if isinstance(row[column], str) else row[column]
    raw = canonical(original).encode()
    old_hash = hashlib.sha256(raw).hexdigest()
    if hashed and old_hash != row["result_hash"]:
        raise ValueError("Historical Replay result hash mismatch")
    packed = await ArtifactStore(tx, tenant_id).pack_result(conn, original)
    if packed == original:
        return None
    compressed = gzip.compress(raw, compresslevel=6, mtime=0)
    backup_hash = hashlib.sha256(compressed).hexdigest()
    backup_key = f"replay-result-backups/{backup_hash}.json.gz"
    await PostgresObjectStore(tx, tenant_id).put_immutable(conn, backup_key, compressed)
    packed["_media_archive"] = {
        "object_ref": backup_key, "sha256": backup_hash, "size": len(compressed),
        "original_sha256": old_hash, "original_size": len(raw), "encoding": "gzip",
    }
    encoded = canonical(packed)
    args = [tenant_id, *identity, encoded]
    assignment = f"{column}=${len(args)}::jsonb"
    if hashed:
        args.append(hashlib.sha256(encoded.encode()).hexdigest())
        assignment += f",result_hash=${len(args)}"
    await conn.execute(
        f"UPDATE {tx.pool.schema}.{table} SET {assignment} WHERE tenant_id=$1 AND {where}", *args,
    )
    return {"identity": list(identity), "before_bytes": len(raw), "after_bytes": len(encoded.encode()),
            "backup_bytes": len(compressed), "original_sha256": old_hash}


async def migrate(tx, tenant_id, *, apply=False):
    schema = tx.pool.schema
    report = {"tenant_id": tenant_id, "applied": apply, "results": {}, "objects_compacted": 0}
    async with tx.tenant_tx(tenant_id) as conn:
        active = await conn.fetchval(
            f"SELECT count(*) FROM {schema}.worker_tasks WHERE tenant_id=$1 "
            "AND status IN ('running','reconciling') "
            "AND kind IN ('skill.validate','replay.run','dataset.run','memory.replay')", tenant_id,
        )
        report["active_replay_tasks"] = active
        report["legacy_objects"] = dict(await conn.fetchrow(
            f"SELECT count(*) AS count,COALESCE(sum(octet_length(content)),0)::bigint AS bytes,"
            f"count(DISTINCT content_hash) AS unique_hashes FROM {schema}.storage_objects "
            "WHERE tenant_id=$1 AND starts_with(key,'ma/replay/')", tenant_id,
        ))
    if apply and active:
        raise RuntimeError("Wait for active Replay tasks before historical media migration")
    for spec in RESULTS:
        table, keys, column, _ = spec
        async with tx.tenant_tx(tenant_id) as conn:
            identities = await conn.fetch(
                f"SELECT {','.join(keys)} FROM {schema}.{table} WHERE tenant_id=$1 AND {column} IS NOT NULL "
                f"AND ({column}::text LIKE '%\"images\"%' OR {column}::text LIKE '%ma/replay/%') "
                f"AND NOT {column} ? '_media_archive' ORDER BY {','.join(keys)}", tenant_id,
            )
        report["results"][table] = {"selected": len(identities), "rewritten": []}
        if not apply:
            continue
        for row in identities:
            async with tx.tenant_tx(tenant_id) as conn:
                change = await rewrite_result(conn, tx, tenant_id, spec, tuple(row[k] for k in keys))
            if change:
                report["results"][table]["rewritten"].append(change)
    if apply:
        async with tx.tenant_tx(tenant_id) as conn:
            keys = await conn.fetch(
                f"SELECT key FROM {schema}.storage_objects WHERE tenant_id=$1 AND starts_with(key,'ma/replay/') "
                "ORDER BY key", tenant_id,
            )
        for row in keys:
            async with tx.tenant_tx(tenant_id) as conn:
                await ArtifactStore(tx, tenant_id).compact_legacy(conn, row["key"])
            report["objects_compacted"] += 1
    return report


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    config = load_bootstrap()
    pool = get_database_pool(dsn=config.storage_pg_dsn, schema=config.storage_pg_schema)
    try:
        report = await migrate(TransactionManager(pool), args.tenant, apply=args.apply)
        args.report.write_text(json.dumps(report, indent=2))
        print(json.dumps({"applied": report["applied"], "objects_compacted": report["objects_compacted"],
                          "report": str(args.report)}))
    finally:
        await pool.aclose()
        pool.close()


if __name__ == "__main__":
    asyncio.run(main())

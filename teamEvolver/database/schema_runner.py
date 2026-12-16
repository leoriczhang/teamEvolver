"""Versioned schema runner.

Applies ``teamEvolver/database/schema/NNN_*.sql`` files in version order through
an explicit ``teamEvolver schema apply`` command. Each file is applied once,
inside its own transaction, and recorded in ``schema_versions`` with its
SHA-256 checksum and apply time. Re-running is idempotent: already-applied
versions are skipped, and a checksum mismatch on a recorded version aborts
(a committed migration must never be edited in place). The earlier, inverse
order of the exact 017/018 migrations is also valid and kept in the ledger.

The runner never creates tables implicitly on import or app start; it is the
only sanctioned path for schema change.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA_DIR = Path(__file__).resolve().parent / "schema"
_FILENAME_RE = re.compile(r"^(\d+)_[a-z0-9_]+\.sql$")

# MA first shipped as 017 (da3280f). The merge with Skill mining (7044251)
# put mining at 017 and moved the identical MA SQL to 018. Some databases
# already applied both in the inverse order. Accept only the complete known
# pair, on disk and in the ledger; neither script is re-executed or re-recorded.
_RENUMBERED_MIGRATIONS = {
    17: ("skill_mining", "ed47e0d7527f9347330aca3cf3a5f3a0a88dbb3e4b9551f8e65e08628126105f"),
    18: ("managed_agents", "ad8aaf3d9abe8f737864cd8d6bada95b8914880a2445cdaecb90625ab18020cb"),
}

# schema_versions is the runner's own ledger. It is bootstrapped before any
# migration so the very first apply can record itself.
_SCHEMA_VERSIONS_DDL = """
CREATE TABLE IF NOT EXISTS {schema}.schema_versions (
    version     INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    checksum    TEXT NOT NULL,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""


@dataclass(frozen=True)
class SchemaMigration:
    version: int
    name: str
    path: Path
    sql: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.encode("utf-8")).hexdigest()


def discover_migrations(schema_dir: Path = SCHEMA_DIR) -> list[SchemaMigration]:
    """Load and version-sort every ``NNN_name.sql`` under *schema_dir*."""
    migrations: list[SchemaMigration] = []
    seen: set[int] = set()
    for path in sorted(schema_dir.glob("*.sql")):
        m = _FILENAME_RE.match(path.name)
        if not m:
            raise ValueError(f"invalid schema filename (expect NNN_name.sql): {path.name}")
        version = int(m.group(1))
        if version in seen:
            raise ValueError(f"duplicate schema version {version}: {path.name}")
        seen.add(version)
        name = path.stem.split("_", 1)[1]
        migrations.append(
            SchemaMigration(version=version, name=name, path=path, sql=path.read_text(encoding="utf-8"))
        )
    migrations.sort(key=lambda mig: mig.version)
    return migrations


class SchemaRunner:
    """Apply pending migrations and record them in ``schema_versions``."""

    def __init__(self, *, schema: str, schema_dir: Path = SCHEMA_DIR) -> None:
        self._schema = schema
        self._schema_dir = schema_dir

    async def _ensure_ledger(self, conn: Any) -> None:
        await conn.execute(_SCHEMA_VERSIONS_DDL.format(schema=self._schema))

    async def _applied(self, conn: Any) -> dict[int, tuple[str, str]]:
        rows = await conn.fetch(
            f"SELECT version, name, checksum FROM {self._schema}.schema_versions ORDER BY version"
        )
        return {int(r["version"]): (str(r["name"]), str(r["checksum"])) for r in rows}

    async def apply(self, conn: Any, *, dry_run: bool = False) -> dict[str, Any]:
        """Apply all pending migrations on *conn* (a platform/admin connection).

        Returns a summary: ``{"applied": [...], "skipped": [...], "pending": [...]}``.
        Aborts (ValueError) if a recorded version's checksum differs from the
        on-disk file — committed migrations are immutable.
        """
        migrations = discover_migrations(self._schema_dir)
        await self._ensure_ledger(conn)
        applied = await self._applied(conn)
        expected = {m.version: (m.name, m.checksum) for m in migrations}
        legacy_ma_order = (
            all(expected.get(v) == entry for v, entry in _RENUMBERED_MIGRATIONS.items())
            and applied.get(17) == _RENUMBERED_MIGRATIONS[18]
            and applied.get(18) == _RENUMBERED_MIGRATIONS[17]
        )
        if legacy_ma_order:
            applied.update(_RENUMBERED_MIGRATIONS)  # Align only the validation view, not the database.

        # Validate all recorded entries before executing any pending migration.
        for mig in migrations:
            recorded = applied.get(mig.version)
            if recorded is not None and recorded[1] != expected[mig.version][1]:
                raise ValueError(
                    f"schema version {mig.version} ({mig.name}) checksum mismatch: "
                    f"recorded {recorded[1][:12]}…, file {expected[mig.version][1][:12]}…; "
                    "committed migrations must not be edited"
                )

        result: dict[str, Any] = {"applied": [], "skipped": [], "pending": []}
        for mig in migrations:
            if mig.version in applied:
                result["skipped"].append(mig.version)
                continue
            if dry_run:
                result["pending"].append(mig.version)
                continue
            async with conn.transaction():
                await conn.execute(mig.sql.replace("{schema}", self._schema))
                await conn.execute(
                    f"INSERT INTO {self._schema}.schema_versions (version, name, checksum) "
                    "VALUES ($1, $2, $3)",
                    mig.version,
                    mig.name,
                    expected[mig.version][1],
                )
            result["applied"].append(mig.version)
        return result

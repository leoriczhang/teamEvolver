"""Tenant-owned immutable artifact bytes and compact evaluation references."""
from __future__ import annotations

import base64
import copy
import hashlib
import mimetypes
import re

from .postgres import PostgresObjectStore

PREFIX = "replay-artifacts/"
SHA256 = re.compile(r"^[0-9a-f]{64}$")


def mime_type(name):
    return {
        ".glb": "model/gltf-binary", ".gltf": "model/gltf+json",
        ".obj": "model/obj", ".stl": "model/stl", ".usdz": "model/vnd.usdz+zip",
    }.get("." + name.rsplit(".", 1)[-1].lower(), mimetypes.guess_type(name)[0] or "application/octet-stream")


def reference(artifact):
    """Only byte identity crosses into a visual evidence reference."""
    return {key: artifact[key] for key in ("object_ref", "sha256", "size", "mime_type")}


def deduplicate_artifacts(artifacts):
    """Merge byte-identical outputs without losing names, rounds or versions."""
    result, indexed = [], {}
    for value in artifacts:
        item = copy.deepcopy(value)
        sha = item.get("sha256") if isinstance(item, dict) else None
        if not isinstance(sha, str) or not SHA256.fullmatch(sha):
            result.append(item)
            continue
        occurrences = item.pop("occurrences", [])
        occurrence = {key: val for key, val in item.items()
                      if key not in {"sha256", "size", "object_ref", "evidence", "evidence_variants"}}
        if occurrence and occurrence not in occurrences:
            occurrences.append(occurrence)
        if sha not in indexed:
            item["occurrences"] = occurrences
            indexed[sha] = item
            result.append(item)
            continue
        kept = indexed[sha]
        if item.get("size") is not None and kept.get("size") is not None and item["size"] != kept["size"]:
            raise ValueError("Byte-identical artifacts have conflicting sizes")
        for occurrence in occurrences:
            if occurrence not in kept["occurrences"]:
                kept["occurrences"].append(occurrence)
        for evidence in [item.get("evidence"), *item.get("evidence_variants", [])]:
            if evidence and evidence != kept.get("evidence") and evidence not in kept.get("evidence_variants", []):
                kept.setdefault("evidence_variants", []).append(evidence)
    return result


class ArtifactStore:
    def __init__(self, tx, tenant_id):
        self.store = PostgresObjectStore(tx, tenant_id)
        self.written = set()
        self.legacy = {}

    async def save(self, conn, name, data):
        sha = hashlib.sha256(data).hexdigest()
        key = PREFIX + sha
        if sha not in self.written:
            await self.store.put_immutable(conn, key, data)
            self.written.add(sha)
        return {"path": name, "object_ref": key, "sha256": sha, "size": len(data), "mime_type": mime_type(name)}

    async def load(self, conn, ref):
        sha = ref.get("sha256")
        if (not isinstance(sha, str) or not SHA256.fullmatch(sha)
                or ref.get("object_ref") != PREFIX + sha or type(ref.get("size")) is not int
                or ref["size"] < 0):
            raise ValueError("Artifact reference mismatch")
        raw = await self.store.get(conn, ref["object_ref"])
        if len(raw) != ref["size"] or hashlib.sha256(raw).hexdigest() != sha:
            raise ValueError("Artifact hash or size mismatch")
        return raw

    async def compact_legacy(self, conn, key):
        """Replace a legacy byte copy atomically with a verified readable alias."""
        if not key.startswith("ma/replay/"):
            raise ValueError("Only legacy Replay artifacts can be compacted")
        raw = await self.store.get(conn, key)
        saved = await self.save(conn, "artifact", raw)
        aliases = f"{self.store.tx.pool.schema}.storage_object_aliases"
        await conn.execute(
            f"INSERT INTO {aliases}(tenant_id,key,target_key,content_hash,size) VALUES($1,$2,$3,$4,$5) "
            "ON CONFLICT(tenant_id,key) DO NOTHING",
            self.store.tenant_id, key, saved["object_ref"], saved["sha256"], saved["size"],
        )
        alias = await conn.fetchrow(
            f"SELECT target_key,content_hash,size FROM {aliases} WHERE tenant_id=$1 AND key=$2",
            self.store.tenant_id, key,
        )
        if dict(alias) != {"target_key": saved["object_ref"], "content_hash": saved["sha256"], "size": saved["size"]}:
            raise ValueError("Legacy artifact alias mismatch")
        await conn.execute(
            f"DELETE FROM {self.store.table} WHERE tenant_id=$1 AND key=$2",
            self.store.tenant_id, key,
        )
        if await self.store.get(conn, key) != raw:
            raise ValueError("Legacy artifact alias verification failed")
        return saved

    async def pack_result(self, conn, value):
        """Normalize legacy embedded visuals at every evaluation write boundary.

        Caller data stays untouched; references remain references on read. Only
        actual visual fields are converted, never arbitrary task text.
        """
        if isinstance(value, list):
            return [await self.pack_result(conn, item) for item in value]
        if not isinstance(value, dict):
            return value
        result = {}
        for key, item in value.items():
            if key == "images" and isinstance(item, list) and value.get("kind") in {"image", "media"}:
                refs = list(value.get("image_refs") or [])
                for image in item:
                    if not isinstance(image, str) or not image.startswith("data:image/") or ";base64," not in image:
                        raise ValueError("Embedded visual evidence must be a base64 image")
                    header, encoded = image.split(";base64,", 1)
                    raw = base64.b64decode(encoded, validate=True)
                    mime = header[5:]
                    saved = await self.save(conn, "preview" + (mimetypes.guess_extension(mime) or ".bin"), raw)
                    ref = {**reference(saved), "mime_type": mime}
                    if ref not in refs:
                        refs.append(ref)
                result["image_refs"] = refs
            elif key != "image_refs" or "images" not in value or value.get("kind") not in {"image", "media"}:
                packed = await self.pack_result(conn, item)
                result[key] = (
                    deduplicate_artifacts(packed) if key == "artifacts" and isinstance(packed, list) else packed
                )
        # Original files from earlier versions already live outside JSON. Move
        # their byte identity to CAS on rewrite, retaining the legacy origin.
        old = result.get("object_ref")
        if isinstance(old, str) and old.startswith("ma/replay/"):
            if old not in self.legacy:
                data = await self.store.get(conn, old)
                if (result.get("sha256") != hashlib.sha256(data).hexdigest()
                        or result.get("size") != len(data)):
                    raise ValueError("Legacy artifact hash or size mismatch")
                self.legacy[old] = await self.save(conn, result.get("path", "artifact"), data)
            result.update({key: val for key, val in self.legacy[old].items() if key != "path"})
            result["legacy_object_ref"] = old
        return result

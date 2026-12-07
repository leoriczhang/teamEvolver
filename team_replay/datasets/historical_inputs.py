"""Freeze independently verified first-turn inputs for historical datasets."""

import base64
import hashlib
import re
from pathlib import PurePosixPath

from .._util import normalize_artifact_rel_path

_IMAGE = re.compile(r"!\[image\]\((img_v3_[A-Za-z0-9_-]+)\)")


def has_feishu_images(text):
    return bool(_IMAGE.search(text))


def first_request(prompt):
    """Remove uploader transport annotations without changing user-authored requirements."""
    if not _IMAGE.search(prompt):
        return prompt.strip()
    prompt = re.split(r"\n\s*已挂载的参考素材\s*\n(?=\s*-\s*/mnt/session/uploads/)", prompt, maxsplit=1)[0]
    return _IMAGE.sub("", prompt).strip()


def freeze_first_images(source, recovered=()):
    """Return the complete proved first-turn image set, or no safe set."""
    turns = source.get("turns") or []
    if not turns or not isinstance(turns[0], dict) or any(
        isinstance(t, dict) and has_feishu_images(t.get("prompt_text") or "") for t in turns[1:]
    ):
        return []
    first = turns[0].get("prompt_text") or ""
    keys = set(_IMAGE.findall(first))
    missing = [row for row in ((source.get("runtime") or {}).get("materials_missing") or [])
               if not isinstance(row, dict) or row.get("resource_type") != "tos"]
    if any(not isinstance(row, dict) or not row.get("file_id") for row in missing):
        return []
    verified, seen, seen_keys = [], set(), set()
    materials = [*(source.get("source_materials") or []), *recovered]
    if len(materials) > 20:
        return []
    total = 0
    for entry in materials:
        if not isinstance(entry, dict) or entry.get("source_turn", 1) != 1:
            return []
        try:
            name = str(entry.get("path") or "").removeprefix("/mnt/session/")
            path = normalize_artifact_rel_path(name)
            leaf = PurePosixPath(path).stem
            matching = {key for key in keys if leaf == key or leaf.endswith("-" + key)}
            if len(matching) > 1 or (
                not matching and (entry.get("source_turn") != 1 or keys)
            ):
                return []
            if matching & seen_keys or not str(entry.get("media_type") or "").startswith("image/"):
                return []
            data = base64.b64decode(entry.get("content_b64") or "", validate=True)
            digest = hashlib.sha256(data).hexdigest()
            total += len(data)
            if path in seen or not 0 < len(data) <= 20 * 1024 * 1024 or total > 64 * 1024 * 1024:
                return []
            if entry.get("sha256") != digest or entry.get("size") != len(data):
                return []
            seen.add(path)
            seen_keys.update(matching)
            verified.append({**entry, "path": path, "input_type": "image", "source_turn": 1})
        except (ValueError, TypeError):
            return []
    if keys != seen_keys:
        return []
    ids = {item.get("original_file_id") for item in verified}
    return verified if all(row["file_id"] in ids for row in missing) else []

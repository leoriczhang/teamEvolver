"""Freeze verified raw user inputs for both dataset purposes."""

import base64
import hashlib
import re
from pathlib import PurePosixPath

from .._util import normalize_artifact_rel_path
from .office_inputs import document_key

_IMAGE = re.compile(r"!\[image\]\((img_v3_[A-Za-z0-9_-]+)\)")
_LINK = re.compile(r"""https?://[A-Za-z0-9%:/?#@!$&*+,;=._~-]+""")


def links(text):
    return {url.rstrip(".,;!?") for url in _LINK.findall(text)}


def archived_user_text(turn):
    if (turn.get("prompt_role") or turn.get("prompt_origin")) in {"system", "developer", "tool", "assistant"}:
        return ""
    if turn.get("is_auto_continuation"):
        return ""
    return str(turn.get("prompt_text") or "").split("<user-prompt-submit-hook>", 1)[0].strip()


def has_feishu_images(text):
    return bool(_IMAGE.search(text))


def first_request(prompt):
    """Remove uploader transport annotations without changing user-authored requirements."""
    if not _IMAGE.search(prompt):
        return prompt.strip()
    prompt = re.split(r"\n\s*已挂载的参考素材\s*\n(?=\s*-\s*/mnt/session/uploads/)", prompt, maxsplit=1)[0]
    return _IMAGE.sub("", prompt).strip()


def missing_uploads(source):
    return [x for x in (source.get("runtime") or {}).get("materials_missing") or []
            if not isinstance(x, dict) or x.get("resource_type") != "tos"]


def _attachment_matches(item, entry, digest):
    source = item.get("source") or {}
    if entry.get("original_file_id") and source.get("file_id") == entry["original_file_id"]:
        return True
    if source.get("type") == "url":
        return isinstance(source.get("url"), str) and (
            hashlib.sha256(source["url"].encode()).hexdigest() == entry.get("source_url_hash")
        )
    try:
        raw = (base64.b64decode(source["data"], validate=True) if source.get("type") == "base64"
               else source["data"].encode() if source.get("type") == "text" else None)
        return raw is not None and hashlib.sha256(raw).hexdigest() == digest
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def _position(turns, entry, digest, filename):
    numbered = set()
    for number, turn in enumerate(turns, 1):
        for item in turn.get("attachments") or []:
            if _attachment_matches(item, entry, digest):
                numbered.add(number)
        for key in _IMAGE.findall(turn.get("prompt_text") or ""):
            if key == filename or filename.endswith("-" + key):
                numbered.add(number)
    if numbered:
        return min(numbered)
    recorded = entry.get("source_turn")
    if type(recorded) is int and 1 <= recorded <= len(turns):
        return recorded
    return 1 if len(turns) == 1 else None


async def prepare_inputs(services, tenant, source):
    turns = source.get("turns") or []
    if not all(isinstance(turn, dict) for turn in turns):
        raise ValueError("Invalid archived turns")
    prompts = [archived_user_text(t) for t in turns]
    user_urls = set().union(*(links(text) for text in prompts))
    docs = {url for url in user_urls if document_key(url)}
    recover = services.extras.get("dataset_recover_documents")
    documents = await recover(tenant, source, docs) if docs and recover else []
    recovered_docs = {tuple(item["source_document"]) for item in documents}
    entries = list(source.get("source_materials") or [])
    missing = missing_uploads(source)
    requested_images = set().union(*(_IMAGE.findall(text) for text in prompts))
    if missing or (requested_images and not entries):
        recover_uploads = services.extras.get("dataset_recover_uploads")
        if recover_uploads:
            entries.extend(await recover_uploads(tenant, source))
        recover_images = services.extras.get("dataset_recover_images")
        known = {PurePosixPath(item.get("path") or "").stem for item in entries if isinstance(item, dict)}
        if recover_images and any(not any(stem == key or stem.endswith("-" + key) for stem in known)
                                  for key in requested_images):
            entries.extend(await recover_images(tenant, source))
    output, seen, served_ids, served_images, total = [], {}, set(), set(), 0
    for item in [*entries, *documents]:
        if not isinstance(item, dict):
            raise ValueError("Invalid archived input")
        path = item.get("path") or ""
        path = normalize_artifact_rel_path(path.removeprefix("/mnt/session/"))
        path = path if path.startswith("uploads/") else "uploads/" + path
        raw = base64.b64decode(item.get("content_b64") or "", validate=True)
        digest = hashlib.sha256(raw).hexdigest()
        if not 0 < len(raw) <= 20 * 1024 * 1024 or item.get("sha256") != digest or item.get("size") != len(raw):
            raise ValueError("Archived input does not match its hash or size")
        filename = PurePosixPath(path).stem
        key = tuple(item.get("source_document", ()))
        number = next((i for i, prompt in enumerate(prompts, 1)
                       if any(document_key(url) == key for url in links(prompt))), None) if (
                           key and key in recovered_docs
                       ) else _position(turns, item, digest, filename)
        if number is None or (path in seen and seen[path] != digest):
            raise ValueError("Archived input turn or path is ambiguous")
        served_ids.add(item.get("original_file_id"))
        served_images.update(key for key in requested_images if key == filename or filename.endswith("-" + key))
        if path in seen:
            continue
        seen[path] = digest
        total += len(raw)
        if len(output) >= 100 or total > 64 * 1024 * 1024:
            raise ValueError("Archived inputs exceed Dataset limits")
        output.append({**item, "path": path, "source_turn": number})
    if requested_images - served_images or any(
        not isinstance(row, dict) or not row.get("file_id") or row["file_id"] not in served_ids for row in missing
    ) or any(
        not any(_attachment_matches(block, item, item["sha256"]) for item in output)
        for turn in turns for block in turn.get("attachments") or []
    ):
        return []
    return output

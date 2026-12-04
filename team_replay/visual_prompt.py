"""Load verified visual references only at the model request boundary."""
from __future__ import annotations

import base64
import hashlib
import json
import subprocess

from teamEvolver.prompts.replay.continuations import VISUAL_SHA_HEADER

MAX_IMAGES = 12
MAX_IMAGE_BYTES = 2 * 1024 * 1024
MAX_TOTAL_BYTES = 8 * 1024 * 1024


def thumbnail(raw):
    """Bound decoded dimensions as well as bytes; never send a full-size canvas."""
    completed = subprocess.run(
        ["ffmpeg", "-v", "error", "-threads", "1", "-i", "pipe:0", "-frames:v", "1",
         "-vf", "scale=w='min(960,iw)':h='min(960,ih)':force_original_aspect_ratio=decrease",
         "-threads", "1", "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1"],
        input=raw, capture_output=True, timeout=20, check=True,
    )
    if not completed.stdout or len(completed.stdout) > MAX_IMAGE_BYTES:
        raise ValueError("Visual preview exceeds model request limit")
    return completed.stdout


def judge_content(payload, harness):
    """Keep source identities in text, bind each attached image to its SHA."""
    visuals, seen, sizes, total = [], {}, {}, 0

    def attach(ref, inline=None):
        nonlocal total
        sha = ref["sha256"]
        if sha in seen:
            if sizes[sha] != ref["size"]:
                raise ValueError("Visual references have conflicting sizes")
            return seen[sha]
        sizes[sha] = ref["size"]
        status = {"sha256": sha, "status": "not_attached", "reason": "visual request limit"}
        if len(visuals) < MAX_IMAGES:
            loader = harness.get("load_artifact")
            if inline is None and not callable(loader):
                raise ValueError("Visual artifact loader unavailable")
            raw = inline if inline is not None else loader(ref)
            if hashlib.sha256(raw).hexdigest() != sha or len(raw) != ref["size"]:
                raise ValueError("Visual artifact hash or size mismatch")
            image = thumbnail(raw)
            if total + len(image) <= MAX_TOTAL_BYTES:
                total += len(image)
                visuals.append((sha, "data:image/jpeg;base64," + base64.b64encode(image).decode()))
                status = {"sha256": sha, "status": "attached"}
        seen[sha] = status
        return status

    def walk(value):
        if isinstance(value, list):
            return [walk(item) for item in value]
        if not isinstance(value, dict):
            return value
        result = {}
        for key, item in value.items():
            if key == "image_refs" and isinstance(item, list):
                result["visual_inputs"] = [{**ref, **attach(ref)} for ref in item]
            elif key == "images" and isinstance(item, list) and value.get("kind") in {"image", "media"}:
                statuses = []
                for image in item:
                    if not isinstance(image, str) or not image.startswith("data:image/") or ";base64," not in image:
                        raise ValueError("Unverified image in visual evidence")
                    raw = base64.b64decode(image.split(";base64,", 1)[1], validate=True)
                    statuses.append(attach({"sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw)}, raw))
                result["legacy_visual_inputs"] = statuses
            else:
                result[key] = walk(item)
        return result

    # A long video run can also archive many intermediate clips and screenshots.
    # Give the named final video its frames before those auxiliaries spend the
    # request budget. Keep the original artifact order and metadata in the text.
    finals = [item for item in payload.get("artifacts") or []
              if isinstance(item, dict)
              and str(item.get("path") or "").rsplit("/", 1)[-1].lower() == "final.mp4"
              and isinstance(item.get("evidence"), dict)
              and item["evidence"].get("kind") == "media"]
    for item in sorted(finals, key=lambda item: item["round"] if type(item.get("round")) is int else 0,
                       reverse=True):
        for ref in item["evidence"].get("image_refs") or []:
            attach(ref)
    safe = walk(payload)
    content = [{"type": "text", "text": json.dumps(safe, ensure_ascii=False)}]
    for sha, url in visuals:
        content.extend([{"type": "text", "text": VISUAL_SHA_HEADER + sha},
                        {"type": "image_url", "image_url": {"url": url}}])
    return content if visuals else content[0]["text"]

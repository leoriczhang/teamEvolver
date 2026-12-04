"""Deterministic evidence from actual artifact bytes; no Agent assertions."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from teamEvolver.storage.artifacts import reference


async def archive_evidence(name, data, saved, save_preview):
    """Probe off-loop, then persist previews before exposing JSON evidence."""
    evidence = await asyncio.to_thread(artifact_evidence, name, data)
    frames = evidence.pop("_frames", [])
    if evidence["kind"] == "image" and evidence["available"]:
        evidence["image_refs"] = [reference(saved)]
    for timestamp, frame in frames:
        preview = await save_preview(name + f".frame-{timestamp:.3f}.jpg", frame)
        evidence.setdefault("image_refs", []).append({**reference(preview), "timestamp_seconds": timestamp})
    return evidence


def artifact_evidence(name, data):
    suffix = Path(name).suffix.lower()
    if suffix in {".json", ".md", ".txt", ".csv"}:
        if len(data) > 1024 * 1024:
            return {"kind": "text", "available": False, "reason": "text evidence exceeds limit"}
        try:
            content = data.decode("utf-8")
            value = json.loads(content) if suffix == ".json" else content
            return {"kind": "json" if suffix == ".json" else "text", "available": True, "content": value}
        except (UnicodeError, ValueError):
            return {"kind": "text", "available": False, "reason": "artifact is not valid text/JSON"}
    if suffix in {".png", ".jpg", ".jpeg", ".webp"}:
        if len(data) > 8 * 1024 * 1024:
            return {"kind": "image", "available": False, "reason": "image evidence exceeds limit"}
        return {"kind": "image", "available": True}
    if suffix in {".glb", ".gltf", ".obj", ".stl", ".fbx", ".ply", ".usd", ".usda", ".usdc", ".usdz", ".blend"}:
        return {"kind": "model3d", "available": True, "size": len(data), "format": suffix[1:],
                "visual_verification": "unavailable", "reason": "3D bytes archived; no rendered preview"}
    if suffix not in {".mp4", ".webm", ".mov", ".mp3", ".wav", ".m4a"}:
        return {"kind": "binary", "available": True, "size": len(data)}
    if not shutil.which("ffprobe") or not shutil.which("ffmpeg"):
        return {"kind": "media", "available": False, "reason": "ffprobe/ffmpeg unavailable"}
    with tempfile.TemporaryDirectory(prefix="te-media-evidence-") as tmp:
        root = Path(tmp)
        path = root / ("artifact" + suffix)
        path.write_bytes(data)
        try:
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
                capture_output=True, timeout=30, check=True,
            )
            info = json.loads(probe.stdout)
            streams = info.get("streams", [])
            video = next((s for s in streams if s.get("codec_type") == "video"), None)
            audio = [s for s in streams if s.get("codec_type") == "audio"]
            duration = float(info.get("format", {}).get("duration") or 0)
            # Default stream selection can miss a corrupt alternate audio
            # track, and ffmpeg can otherwise exit zero after decode errors.
            decoded = subprocess.run(
                ["ffmpeg", "-v", "error", "-xerror", "-i", str(path),
                 "-map", "0:v?", "-map", "0:a?", "-f", "null", "-"],
                capture_output=True, timeout=60, check=True,
            )
            if decoded.stderr.strip():
                raise ValueError("Decoder reported an error")
            result = {"kind": "media", "available": True, "decodable": True, "duration_seconds": duration,
                      "audio_tracks": len(audio), "streams": [
                          {k: s[k] for k in ("codec_type", "codec_name", "width", "height", "sample_rate", "channels")
                           if k in s} for s in streams]}
            if video:
                result.update(width=video.get("width"), height=video.get("height"), _frames=[])
                for index, fraction in enumerate((0.1, 0.5, 0.9)):
                    frame = root / f"frame-{index}.jpg"
                    subprocess.run(
                        ["ffmpeg", "-v", "error", "-ss", str(duration * fraction), "-i", str(path),
                         "-frames:v", "1", "-vf", "scale=960:-2", str(frame)],
                        capture_output=True, timeout=30, check=True,
                    )
                    if frame.exists():
                        result["_frames"].append((duration * fraction, frame.read_bytes()))
                if not result["_frames"]:
                    result.update(available=False, reason="video frame extraction failed")
            return result
        except (OSError, ValueError, subprocess.SubprocessError):
            return {"kind": "media", "available": False, "decodable": False, "reason": "media decode/probe failed"}

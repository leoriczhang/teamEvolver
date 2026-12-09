"""Give media checks the verified final video and its actual audio, without rerendering."""

from __future__ import annotations

import base64
import hashlib
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from .artifacts import display_paths

MEDIA_MODES = {"video", "audio", "audio_video"}
AV_MODEL = "doubao-seed-2-0-lite-260428"


def _final_media(artifacts, response):
    paths = set(display_paths(response))
    matched = {}
    def round_number(value):
        return value if type(value) is int else 0

    for item in artifacts:
        if not isinstance(item, dict) or not item.get("sha256") or not item.get("object_ref"):
            continue
        if (item.get("evidence") or {}).get("kind") != "media":
            continue
        versions = [item, *(m for m in item.get("occurrences") or [] if isinstance(m, dict))]
        for version in versions:
            name = str(version.get("path") or "").removeprefix("/mnt/session/outputs/")
            hits = paths & {name}
            if "/" not in name and not hits:
                hits = {path for path in paths if Path(path).name == name}
            if len(hits) == 1:
                entries = matched.setdefault(next(iter(hits)), {})
                prior = entries.get(item["sha256"])
                stamp = round_number(version.get("round"))
                if prior is None or stamp > prior[0]:
                    entries[item["sha256"]] = (stamp, item)
    result = {}
    for entries in matched.values():
        latest = max(stamp for stamp, _ in entries.values())
        for sha, (stamp, item) in entries.items():
            if stamp == latest:
                result[sha] = item
    return list(result.values())


def prepare_media(artifacts, response, harness, checks):
    """Use only the final response's deliverable, identified by archived bytes."""
    modes = {c["evidence_mode"] for c in checks}
    if (urlsplit(str(harness.get("base_url") or "")).hostname != "ark.cn-beijing.volces.com"
            or not callable(harness.get("load_artifact"))):
        raise ValueError("No audio/video capable Judge configured for this endpoint")
    files = _final_media(artifacts, response)
    if len(files) != 1:
        raise ValueError("Exactly one archived final media deliverable could not be identified")
    [ref] = files
    info = ref["evidence"]
    if not info.get("decodable") or not 0 < (duration := info.get("duration_seconds", 0)) <= 120:
        raise ValueError("Final media is not verified decodable or exceeds the 120 second assessment limit")
    if type(ref.get("size")) is not int or not 0 < ref["size"] <= 128 * 1024 * 1024:
        raise ValueError("Final media exceeds the download limit")
    raw = harness["load_artifact"](ref)
    if len(raw) != ref["size"] or hashlib.sha256(raw).hexdigest() != ref["sha256"]:
        raise ValueError("Final media byte identity mismatch")
    want_video = bool(modes & {"video", "audio_video"})
    want_audio = bool(modes & {"audio", "audio_video"})
    audio_present = bool(info.get("audio_tracks"))
    if want_audio and audio_present and info.get("audio_tracks") != 1:
        raise ValueError("Final media has multiple audio tracks and no unique track to assess")
    with tempfile.TemporaryDirectory(prefix="te-replay-av-") as root:
        path = Path(root) / "final-media"
        path.write_bytes(raw)

        def encode(args, budget):
            out = subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "1", "-i", str(path),
                 *args, "pipe:1"], capture_output=True, timeout=45, check=True,
            ).stdout
            if not 0 < len(out) <= budget:
                raise ValueError("Media evidence exceeds the Judge request limit")
            return base64.b64encode(out).decode("ascii")

        visual = []
        if want_video:
            video = encode(
                ["-map", "0:v:0", "-an", "-vf", "fps=4,scale='min(720,iw)':-2",
                 "-c:v", "libx264", "-threads", "1", "-preset", "veryfast", "-crf", "25",
                 "-pix_fmt", "yuv420p", "-movflags", "frag_keyframe+empty_moov", "-f", "mp4"],
                18 * 1024 * 1024,
            )
            visual.append({"type": "video_url", "video_url": {"url": "data:video/mp4;base64," + video, "fps": 4}})
        if want_audio and audio_present:
            audio = encode(["-map", "0:a:0", "-vn", "-ar", "32000", "-c:a", "libmp3lame",
                            "-b:a", "96k", "-f", "mp3"], 2 * 1024 * 1024)
            visual.append({"type": "input_audio", "input_audio": {"data": audio, "format": "mp3"}})
    return {
        "path": ref["path"], "sha256": ref["sha256"], "start_seconds": 0, "duration_seconds": duration,
        "audio_attached": want_audio and audio_present, "video_attached": want_video,
        "video_sampling_fps": 4 if want_video else None, "verified_audio_tracks": info.get("audio_tracks"),
    }, visual

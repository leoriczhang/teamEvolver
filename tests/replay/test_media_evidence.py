import asyncio
import hashlib
import json
import shutil
import subprocess

import pytest

from team_replay import visual_prompt
from team_replay.evidence import archive_evidence, artifact_evidence
from tests.support.managed_agents import save_artifact


def test_real_video_and_audio_are_decoded_and_sampled(tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("ffmpeg and ffprobe required")
    path = tmp_path / "micro.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=teal:s=160x90:r=10:d=1",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-strict", "-2", "-threads", "1", "-shortest", "-movflags", "+faststart", str(path)],
        check=True, capture_output=True, timeout=30,
    )
    actual = artifact_evidence("micro.mp4", path.read_bytes())
    assert actual["available"] and actual["decodable"]
    assert (actual["width"], actual["height"]) == (160, 90)
    assert actual["audio_tracks"] == 1
    assert 0.9 <= actual["duration_seconds"] <= 1.2
    assert len(actual["_frames"]) == 3
    assert all(frame.startswith(b"\xff\xd8") for _, frame in actual["_frames"])
    previews = {}

    async def save(name, raw):
        previews[hashlib.sha256(raw).hexdigest()] = raw
        return await save_artifact(name, raw, "session")

    async def archived():
        raw = path.read_bytes()
        return await archive_evidence("micro.mp4", raw, await save("micro.mp4", raw), save)

    stored = asyncio.run(archived())
    assert "_frames" not in stored and "images" not in stored
    assert len(stored["image_refs"]) == 3
    assert all(ref["sha256"] in previews for ref in stored["image_refs"])
    invalid = artifact_evidence("claimed-video.mp4", b"The Agent says the video exists")
    assert not invalid["available"] and not invalid["decodable"]
    # Keep the valid front metadata but truncate a media packet. The decoder
    # must reject it even though ffprobe still recognizes the advertised video.
    path.write_bytes(path.read_bytes()[:-512])
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name",
                            "-of", "csv=p=0", str(path)], check=True, capture_output=True, timeout=30)
    assert probe.stdout.strip() == b"h264"
    truncated = artifact_evidence("truncated.mp4", path.read_bytes())
    assert not truncated["decodable"]


def test_original_final_frames_are_attached_before_intermediates(monkeypatch):
    monkeypatch.setattr(visual_prompt, "MAX_IMAGES", 2)
    raw = {name: name.encode() for name in ("aux1", "aux2", "old", "new")}
    monkeypatch.setattr(visual_prompt, "thumbnail", lambda data: data)

    def artifact(name, path, round_num):
        blob = raw[name]
        return {"path": path, "round": round_num, "evidence": {"kind": "media", "image_refs": [{
            "object_ref": name, "sha256": hashlib.sha256(blob).hexdigest(), "size": len(blob),
            "timestamp_seconds": 30.0,
        }]}}

    artifacts = [artifact("aux1", "draft.mov", 2), artifact("aux2", "segment.mp4", 2),
                 artifact("old", "final.mp4", 1), artifact("new", "/mnt/session/outputs/final.mp4", 2)]
    result = visual_prompt.judge_content(
        {"artifacts": artifacts}, {"load_artifact": lambda ref: raw[ref["object_ref"]]},
    )
    text = json.loads(result[0]["text"])
    assert [row["path"] for row in text["artifacts"]] == [row["path"] for row in artifacts]
    assert [row["evidence"]["visual_inputs"][0]["status"] for row in text["artifacts"]] == [
        "not_attached", "not_attached", "attached", "attached",
    ]
    assert result[1]["text"].endswith(hashlib.sha256(raw["new"]).hexdigest())

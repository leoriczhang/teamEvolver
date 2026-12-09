import hashlib
import shutil
import subprocess

import pytest

from team_replay.judging import judge_checklist
from team_replay.media_judge import _final_media
from team_replay.policy import pending_disclosure_items, progressive_replay_decision

SOUND = {"id": "D04", "kind": "output", "text": "界面点按伴随可听的反馈音", "evidence_mode": "audio_video"}
TEXT = {"id": "D01", "kind": "output", "text": "最终回复交代可取得的交付物"}
INTERACTIONS = [{"prompt": "制作广告", "response": "<display>/mnt/session/outputs/final.mp4</display>"}]


def completion_for(status, evidence):
    return {"items": [{"id": row, "status": status, "satisfied": status == "passed", "evidence": evidence}
                      for row in (["D01"] if status == "passed" else ["D04"])],
            "all_satisfied": status == "passed", "positive_observations": []}


def test_missing_media_preserves_passed_checks_and_asks_for_evidence_only():
    def model(**kwargs):
        assert [row["id"] for row in kwargs["payload"]["checklist"]] == ["D01"]
        return completion_for("passed", "回复提供交付链接")

    report = judge_checklist(harness={}, checklist=[TEXT, SOUND], interactions=INTERACTIONS,
                             messages=[], artifacts=[], completion=model)
    assert report["judge"] == "model"
    assert report["satisfied_ids"] == ["D01"]
    assert report["unassessed_ids"] == ["D04"] and report["unmet_ids"] == []
    [pending] = pending_disclosure_items([TEXT, SOUND], report)
    assert pending["id"] == "D04" and pending["request_evidence"]
    decision = progressive_replay_decision(efficiency={}, baseline_checklist=report, candidate_checklist=report)
    assert decision["verdict"] == "inconclusive" and decision["decision_basis"] == "checklist_evidence_unavailable"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is needed for the media test")
def test_specialized_judge_receives_both_channels_of_the_archive_and_can_report_real_failure(tmp_path):
    path = tmp_path / "final.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:size=160x120:duration=1",
                    "-f", "lavfi", "-i", "sine=frequency=900:duration=1", "-shortest", "-c:v", "libx264",
                    "-threads", "1", str(path)], check=True)
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    ref = {"path": "final.mp4", "sha256": digest, "size": len(data), "object_ref": "fixture",
           "evidence": {"kind": "media", "decodable": True, "audio_tracks": 1, "duration_seconds": 1.0}}

    def model(**kwargs):
        assert kwargs["payload"]["verified_media"]["sha256"] == digest
        assert [item["type"] for item in kwargs["harness"]["media_content"]] == ["video_url", "input_audio"]
        return completion_for("failed", "整段为黑屏加持续纯音，没有可见 App 操作。")

    report = judge_checklist(harness={"base_url": "https://ark.cn-beijing.volces.com/api/v3",
                                     "load_artifact": lambda _: data},
                             checklist=[SOUND], interactions=INTERACTIONS,
                             messages=[], artifacts=[ref], completion=model)
    assert report["unmet_ids"] == ["D04"] and not report["unassessed_count"]
    assert report["media_evidence"]["sha256"] == digest


def test_rejudging_redelivery_uses_the_latest_archived_bytes_for_the_same_output_path():
    old = {"path": "final.mp4", "evidence": {"kind": "media"}, "sha256": "old", "object_ref": "old", "round": 1}
    new = {**old, "sha256": "new", "object_ref": "new", "round": 2}
    response = INTERACTIONS[0]["response"]
    assert _final_media([new, old], response) == [new]
    assert len(_final_media([new, {**old, "round": 2}], response)) == 2

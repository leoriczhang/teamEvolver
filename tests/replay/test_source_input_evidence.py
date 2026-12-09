import base64
import hashlib
import json
from types import SimpleNamespace

import pytest

from team_replay.datasets.candidate_selection import sample_history
from team_replay.datasets.historical import HistoricalSourceExcluded, historical_case
from team_replay.datasets.historical_inputs import prepare_inputs
from team_replay.datasets.office_inputs import archived_document_materials


def test_only_complete_feishu_read_from_the_original_authorized_path_is_frozen():
    url = "https://www.feishu.cn/docx/Recorded"
    archive_path = "/mnt/session/storage/feishu-documents/Recorded.txt"
    call = {"id": "auth", "type": "agent.custom_tool_use", "name": "authorize_feishu_doc", "input": {"url": url}}
    auth = {"id": "receipt", "type": "user.custom_tool_result", "custom_tool_use_id": "auth",
            "content": [{"text": f"正文已保存到生产沙箱：{archive_path}"}]}
    read = {"id": "read", "type": "agent.tool_use", "name": "read", "input": {"file_path": archive_path}}
    output = {"id": "body", "type": "agent.tool_result", "tool_use_id": "read",
              "content": [{"text": "     1\tTitle\n     2\tBody"}]}
    [file] = archived_document_materials([call, auth, read, output], ["https://feishu.doubao.com/docx/Recorded"])
    assert base64.b64decode(file["content_b64"]) == b"Title\nBody\n"
    assert file["authorization_event_id"] == "receipt" and file["read_event_id"] == "body"
    assert not archived_document_materials([call, auth, read, output], [url + "#share-section"])
    assert not archived_document_materials([call, auth, read, {**output, "content": [{"text": "2\tPartial"}]}], [url])
    assert not archived_document_materials([call, auth, read, {**output, "is_error": True}], [url])


@pytest.mark.asyncio
async def test_archive_recovers_uploaded_pdf_without_advancing_a_later_attachment():
    raw = b"original document"
    data = base64.b64encode(raw).decode()
    upload = {"type": "document", "source": {"type": "base64", "data": data}}
    file = {"path": "/mnt/session/uploads/原稿.pdf", "sha256": hashlib.sha256(raw).hexdigest(),
            "size": len(raw), "content_b64": data, "input_type": "document", "media_type": "application/pdf"}
    source = {"session_id": "source", "source_materials": [file], "turns": [
        {"prompt_text": "写一份讲解稿。", "response_text": "先给提纲。"},
        {"prompt_text": "这份是原稿。", "attachments": [upload], "response_text": "讲解稿已完成。"},
    ]}
    [saved] = await prepare_inputs(SimpleNamespace(extras={}), "studio", source)
    assert saved["path"] == "uploads/原稿.pdf" and saved["source_turn"] == 2

    class Model:
        async def chat(self, *args, **kwargs):
            return json.dumps({"query": "写一份讲解稿。", "first_task_turn": 1, "final_reply_turn": 2,
                               "request_sources": [{"turn": 1, "quote": "写一份讲解稿。"}],
                               "checks": [{"kind": "output", "text": "交付讲解稿", "turn": 1,
                                           "role": "user", "quote": "写一份讲解稿。", "evidence_mode": "text",
                                           "coverage": "both", "change_path": "SKILL.md"}]})

    with pytest.raises(HistoricalSourceExcluded, match="material_arrived_after_task"):
        await historical_case(Model(), source, "studio", materials=[saved],
                              candidate_change={"proposal": {"files": [{"path": "SKILL.md"}]}})


def test_same_input_with_a_different_checklist_does_not_replay_twice():
    def case(sha, check):
        return {"query": "制作讲解视频", "materials": [{"sha256": sha, "path": check + ".pdf"}],
                "checks": [{"text": check}]}

    rows = [
        {"dataset_id": "same-file", "case": case("a", "历史验收条件")},
        {"dataset_id": "different-file", "case": case("b", "历史验收条件")},
    ]
    selected = sample_history(rows, [case("a", "候选验收条件")], seed=1)
    assert [row["dataset_id"] for row in selected] == ["different-file"]

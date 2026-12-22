"""Verify the dataset page never loads the archived Session snapshots."""
from __future__ import annotations

import base64
import copy
import hashlib
import json

import pytest

from team_replay.datasets.repository import DatasetRepository
from team_replay.repository import ReplayRepository
from teamEvolver.storage.json_snapshots import JsonSnapshots
from teamEvolver.storage.postgres import PostgresObjectStore
from tests.support.app import H, _login, _pod
from tests.support.postgres import _run
from tests.support.replay import document


@pytest.mark.postgres
def test_dataset_page_and_history_do_not_load_session_snapshots(pg_env, tmp_path, monkeypatch):
    doc = document()
    first = doc["cases"][0]
    first["provenance"].update(
        session_id="Sesn-First", trace_id="Trace-First", session_snapshot={"events": ["x" * 300_000]},
    )
    second = copy.deepcopy(first)
    second.update(case_id="case-2", query="Review 100% of the results")
    second["provenance"].update(
        session_id="Sesn-Second", trace_id="Trace-Second", session_snapshot={"events": ["y" * 300_000]},
    )
    doc["cases"].append(second)
    repo = DatasetRepository(pg_env.tx)

    async def seed(conn):
        saved = await repo.save(conn, tenant_id="default", document=doc)
        await repo.archive_case(
            conn, tenant_id="default", dataset_id="ds-test", revision=saved["revision"],
            case_id="case-2", reason="Historical baseline", fingerprint={},
        )

    _run(pg_env, "default", seed)
    loads = []
    load = JsonSnapshots._load

    async def track_load(self, conn, reference):
        loads.append(reference["key"])
        return await load(self, conn, reference)

    monkeypatch.setattr(JsonSnapshots, "_load", track_load)
    with _pod(pg_env, tmp_path, monkeypatch, pod="dataset") as client:
        _login(client, bootstrap=True)
        path = "/api/datasets/ds-test"

        from teamEvolver.managed_agents import MAError

        async def unavailable(*args, **kwargs):
            raise MAError(503, "Offline")

        monkeypatch.setattr(client.app.state.services.extras["cloud_skill_provider"], "load", unavailable)
        listing = client.get("/api/datasets", headers=H)
        assert listing.status_code == 200 and listing.json()["total"] == 1

        def page(**params):
            response = client.get(path, headers=H, params=params)
            assert response.status_code == 200, response.text[:300]
            return response.json()

        first_page = page(limit=1)
        assert not loads, "dataset page hydrated full Session snapshots"
        assert first_page["case_count"] == first_page["total"] == 2
        assert first_page["archived_case_count"] == 1
        assert first_page["archived_cases"][0]["case_id"] == "case-2"
        row = first_page["cases"][0]
        assert row["case_id"] == "case-1"
        assert row["provenance"] == {"session_id": "Sesn-First", "trace_id": "Trace-First"}
        assert row["checks"] == first["checks"]
        assert page(limit=1, offset=1)["cases"][0]["case_id"] == "case-2"
        assert page(limit=1, offset=2)["total"] == 2
        assert page(search="trace-second")["cases"][0]["case_id"] == "case-2"
        assert page(search="sesn-first")["cases"][0]["case_id"] == "case-1"
        assert page(search="100%")["cases"][0]["case_id"] == "case-2"
        assert page(search="100_")["total"] == 0
        assert client.get(path + "/runs", headers=H).json()["total"] == 0
        assert not loads, "listing or searching hydrated full Session snapshots"

        response = client.get(path + "/cases/case-2", headers=H)
        assert response.status_code == 200
        assert response.json()["provenance"]["session_snapshot"] == second["provenance"]["session_snapshot"]
        assert len(loads) == 1
        assert client.get(path + "/cases/missing", headers=H).status_code == 404
        assert client.get(path, headers={"X-Tenant-Id": "alpha"}).status_code == 404
        assert client.post(path + "/runs", headers=H, json={}).status_code == 503


@pytest.mark.postgres
@pytest.mark.parametrize("historical", [False, True])
def test_case_summary_opens_without_snapshot_and_loads_bounded_transcript_on_demand(
    pg_env, tmp_path, monkeypatch, historical,
):
    doc = document()
    case = doc["cases"][0]
    reply = "Z" * 130_000
    video, picture, svg = b"test MP4 bytes", b"archived image bytes", b"<svg>no inline SVG</svg>"

    def attachment(path, data, **meta):
        return {"path": path, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                "content_b64": base64.b64encode(data).decode(), **meta}

    archived_image = attachment("input/first.jpg", picture, source_turn=1, original_file_id="first")
    snapshot = {"turns": [{"prompt_text": "Original prompt", "response_text": reply,
                            "tools": [{"body": "raw tools must not reach the transcript"}],
                            "attachments": [{"type": "image", "source": {"file_id": "first"}}]},
                           {"prompt_role": "tool", "prompt_text": "internal-only", "response_text": "hidden"},
                           {"prompt_text": "Next", "response_text": "Seen", "attachments": [
                               {"type": "video", "source": {"mount_path": "uploads/missing.mp4"}},
                           ]}] + [{"prompt_text": "Prompt", "response_text": "Reply"}] * 38,
                "source_materials": [archived_image], "events": ["large archive omitted from preview" * 10_000]}
    case["provenance"].update(session_id="original", trace_id="trace", session_snapshot=snapshot)
    files = [attachment("uploads/input.mp4", video, source_turn=1), attachment("uploads/example.svg", svg)]
    case["materials"] = [{k: v for k, v in item.items() if k != "content_b64"} for item in files]
    repo, runs = DatasetRepository(pg_env.tx), ReplayRepository(pg_env.tx)

    async def seed(conn):
        saved = await repo.save(conn, tenant_id="default", document=doc,
                                files=[{k: item[k] for k in ("path", "content_b64")} for item in files])
        if historical:
            frozen = await repo.freeze(conn, "ds-test")
            await runs.accept(conn, tenant_id="default", domain="dataset", run_id="run-a", subject_id="ds-test",
                              dataset_id="ds-test", request={}, payload={"dataset": frozen})
        case["query"] = "New revision"
        case["provenance"].pop("session_snapshot")
        case["materials"] = []
        await repo.save(conn, tenant_id="default", document=doc, expected_revision=saved["revision"])

    _run(pg_env, "default", seed)
    reads = []
    read = PostgresObjectStore.get

    async def track_snapshot(self, conn, key):
        if key.startswith("session-snapshots/"):
            reads.append(key)
        return await read(self, conn, key)

    monkeypatch.setattr(PostgresObjectStore, "get", track_snapshot)
    base = "/api/datasets/ds-test" + ("/runs/run-a" if historical else "")
    path = base + "/cases/case-1"
    version = {} if historical else {"revision": 1}
    with _pod(pg_env, tmp_path, monkeypatch, pod="case-views") as client:
        _login(client, bootstrap=True)
        summary = client.get(path, headers=H, params={"view": "summary", **version})
        assert summary.status_code == 200
        assert len(summary.content) < 4096 and not reads
        assert summary.json() == {
            "case_id": "case-1", "query": "Execute the task", "skill_ids": case["skill_ids"],
            "checks": case["checks"], "metadata": {}, "has_session_snapshot": True,
            "provenance": {"session_id": "original", "trace_id": "trace"},
            "attachments": [
                {"index": 0, "name": "input.mp4", "size": len(video), "sha256": files[0]["sha256"],
                 "kind": "video", "source_turn": 1, "available": True},
                {"index": 1, "name": "example.svg", "size": len(svg), "sha256": files[1]["sha256"],
                 "kind": "file", "available": True},
            ],
            **({} if historical else {"dataset_revision": 1}),
        }
        media = client.get(path, headers=H, params={"view": "material", "index": 0, **version})
        assert media.status_code == 200 and media.content == video
        assert media.headers["content-type"] == "video/mp4" and media.headers["x-content-type-options"] == "nosniff"
        other_file = client.get(path, headers=H, params={"view": "material", "index": 1, **version})
        assert other_file.status_code == 200 and other_file.content == svg
        assert other_file.headers["content-type"] == "application/octet-stream"
        assert other_file.headers["content-disposition"] == "attachment"
        assert client.get(path, headers=H, params={"view": "material", "index": -1, **version}).status_code == 422
        assert client.get(path, headers=H, params={"view": "material", "index": 2, **version}).status_code == 404
        for view in ("snapshot", "material", "original_material"):
            outside = client.get(path, headers={"X-Tenant-Id": "alpha"},
                                 params={"view": view, "index": 0, **version})
            assert outside.status_code == 404
        assert client.get(base + "/cases/no-such-case", headers=H, params={"view": "summary"}).status_code == 404
        assert not reads

        preview = client.get(path, headers=H, params={"view": "transcript", **version})
        assert preview.status_code == 200 and len(reads) == 1
        transcript = preview.json()
        assert transcript["turn_count"] == 40 and transcript["next_cursor"]
        assert transcript["turns"][0]["prompt_text"] == "Original prompt"
        assert len(preview.content) < 101 * 1024
        assert "tools" not in transcript["turns"][0] and b"large archive" not in preview.content
        archived, missing = transcript["original_attachments"]
        assert archived["name"] == "first.jpg" and archived["kind"] == "image" and archived["available"]
        assert missing == {"name": "missing.mp4", "kind": "video", "source_turn": 3, "available": False, "index": None}
        while transcript["next_cursor"]:
            page = client.get(path, headers=H,
                              params={"view": "transcript", "cursor": transcript["next_cursor"], **version})
            assert page.status_code == 200 and b"internal-only" not in page.content
            transcript["turns"].extend(page.json()["turns"])
            transcript["next_cursor"] = page.json()["next_cursor"]
        assert "".join(t["response_text"] for t in transcript["turns"] if t["turn"] == 1) == reply
        assert len({t["turn"] for t in transcript["turns"]}) == 40

        original = client.get(path, headers=H, params={"view": "original_material", "index": 0, **version})
        assert original.status_code == 200 and original.content == picture
        assert original.headers["content-type"] == "image/jpeg"
        download = client.get(path, headers=H, params={"view": "snapshot", **version})
        assert download.status_code == 200 and download.json() == snapshot
        assert download.headers["content-disposition"].startswith("attachment;")
        if not historical:
            current = client.get(path, headers=H, params={"view": "summary"}).json()
            assert current["dataset_revision"] == 2 and not current["has_session_snapshot"]
            assert client.get(path, headers=H, params={"view": "transcript"}).status_code == 404


@pytest.mark.postgres
@pytest.mark.parametrize("archived_root", ["valid", "missing", "mismatch"])
def test_transcript_recovers_archived_root_without_exposing_children(pg_env, tmp_path, monkeypatch, archived_root):
    events = [
        {"id": "root-start", "type": "session.thread_status_running", "session_thread_id": "root"},
        {"id": "helper-start", "type": "session.thread_status_running", "session_thread_id": "helper"},
        {"id": "wrong-round", "type": "agent.message", "session_thread_id": "root", "content": "Not in this Case"},
    ]
    raw = json.dumps(events).encode()
    sha = hashlib.sha256(raw).hexdigest()
    ref = f"ma/events/{sha}"
    doc = document()
    doc["cases"][0]["provenance"]["session_snapshot"] = {
        "runtime": {"type": "managed-agents"},
        "meta": {"raw_events": {"object_ref": ref, "size": len(raw), "sha256": sha}},
        "turns": [
            {"prompt_text": "First", "response_text": "", "messages": [
                {"role": "assistant", "session_thread_id": "helper", "content": "Private helper draft"},
                {"role": "assistant", "session_thread_id": "root", "content": "Root delivered the drawing."},
                {"role": "assistant", "session_thread_id": "root", "content": [{"type": "text", "text": "Done."}]},
                {"role": "assistant", "session_thread_id": "root", "ma_event": {}, "content": "Internal handoff"},
                {"role": "assistant", "session_thread_id": "root", "content": "Planning", "tool_calls": [{"id": "t"}]},
                {"role": "tool", "session_thread_id": "root", "content": "Tool log"},
            ]},
            {"prompt_text": "Second", "response_text": "", "messages": [
                {"role": "assistant", "session_thread_id": "helper", "content": "Another draft"},
            ]},
            {"prompt_text": "Third", "response_text": "", "messages": [
                {"role": "assistant", "content": "Plain assistant reply"},
            ]},
            {"prompt_text": "Fourth", "response_text": "Already projected", "messages": [
                {"role": "assistant", "session_thread_id": "root", "content": "Do not duplicate"},
            ]},
        ],
    }

    async def seed(conn):
        if archived_root != "missing":
            raw_events = raw if archived_root == "valid" else raw.replace(b'"root"', b'"fake"')
            await PostgresObjectStore(pg_env.tx, "default").put(conn, ref, raw_events)
        await DatasetRepository(pg_env.tx).save(conn, tenant_id="default", document=doc)

    _run(pg_env, "default", seed)
    with _pod(pg_env, tmp_path, monkeypatch, pod="case-root") as client:
        _login(client, bootstrap=True)
        response = client.get("/api/datasets/ds-test/cases/case-1", headers=H, params={"view": "transcript"})
        assert response.status_code == 200
        assert [turn["response_text"] for turn in response.json()["turns"]] == [
            "Root delivered the drawing.\nDone." if archived_root == "valid" else "",
            "", "Plain assistant reply", "Already projected",
        ]

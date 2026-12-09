"""Verify the dataset page never loads the archived Session snapshots."""
from __future__ import annotations

import copy

import pytest

from team_replay.datasets.repository import DatasetRepository
from teamEvolver.storage.json_snapshots import JsonSnapshots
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

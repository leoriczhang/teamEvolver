from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from team_skills.candidates.repository import CandidateRepository
from team_skills.config import BundleLimits, load_skills_config
from team_skills.evolution import merge_dependencies as peers
from team_skills.evolution.repository import EvolutionRepository
from team_skills.library.repository import SkillLibraryRepository
from teamEvolver.config_runtime import ConfigRepository
from teamEvolver.runtime.repository import WorkerTaskRepository
from tests.support.postgres import _run
from tests.support.skills import _skill_md


def test_edits_require_exact_original_evidence_and_preserve_nonselected_bytes():
    b = {"SKILL.md": b"# Main\n", "references/policy.md": b"one\r\nold owner\r\nthree\r\n", "asset": b"\xff"}
    edit = {"path": "references/policy.md", "start": 2, "end": 2, "quote": "old owner", "replacement": "new owner"}
    d = {"status": "change", "reason": "handoff", "edits": [edit]}
    assert peers.apply_edits(b, d) == {**b, "references/policy.md": b"one\r\nnew owner\r\nthree\r\n"}
    for bad in ([edit, edit], [{**edit, "quote": "invented"}], [{**edit, "path": "../elsewhere"}]):
        with pytest.raises(ValueError):
            peers.apply_edits(b, {**d, "edits": bad})


@pytest.mark.postgres
def test_impact_job_updates_one_existing_draft_preserves_unrelated_and_is_repeatable(pg_env, monkeypatch):
    tx, tenant = pg_env.tx, "alpha"
    lib, repo = SkillLibraryRepository(tx), CandidateRepository(tx)
    services = SimpleNamespace(tx=tx, extras={"config_repo": ConfigRepository(tx)}, tasks=SimpleNamespace(
        enqueue=WorkerTaskRepository(tx).enqueue, require_current=AsyncMock()))
    from team_skills.evolution.consolidation import catalog
    async def setup(c):
        cfg = await load_skills_config(services.extras["config_repo"], c)
        for name in ("main", "retired", "director", "art"):
            await lib.commit_bundle(c, tenant_id=tenant, name=name, bundle={"SKILL.md": _skill_md(name)},
                                    limits=BundleLimits(), mutation_id=name)
        child = await repo.create(c, tenant_id=tenant, skill_name="director", base_version=1, limits=BundleLimits(),
                                  bundle={"SKILL.md": _skill_md("director"), "policy.txt": b"keep\nold reviewer\n"})
        rows = {r["name"]: r for r in await catalog(c, tx)}
        main = await repo.create(c, tenant_id=tenant, skill_name="main", base_version=1, limits=BundleLimits(),
            bundle={"SKILL.md": _skill_md("main", body="Review locally")}, detail={"routing_merge": {
                "target": "main", "sources": [rows["retired"]], "reason": "self-review"}})
        job = await peers.enqueue(c, services, tenant, cfg, main)
        return cfg, main["candidate_id"], child["candidate_id"], job
    cfg, mid, cid, job = _run(pg_env, tenant, setup)

    async def model(_, __, data, ___, ____):
        if data["peer"] == "director" and "old reviewer" in data["files"]["policy.txt"]["lines"]:
            return {"status": "change", "reason": "self review", "edits": [
                {"path": "policy.txt", "start": 2, "end": 2, "quote": "old reviewer", "replacement": "self review"}]}
        return {"status": "unchanged", "reason": "compatible", "edits": []}
    monkeypatch.setattr(peers, "ask", model)
    monkeypatch.setattr(peers, "model_for", AsyncMock())
    for i in range(2):
        cmd = _run(pg_env, tenant, lambda c: EvolutionRepository(tx).command(c, job))
        tx.pool.run(peers.run(SimpleNamespace(task_id=job, tenant_id=tenant), services, cmd["payload"]))
        primary = _run(pg_env, tenant, lambda c: repo.require(c, mid))
        result = {r["name"]: r for r in primary["detail"]["routing_merge"]["dependencies"]["peers"]}
        assert result["art"]["status"] == "unchanged" and result["director"]["candidate_id"] == cid
        assert result["director"]["status"] == ("staged", "compatible_draft")[i]
        assert primary["revision"] == 1 and _run(pg_env, tenant, lambda c: repo.require(c, cid))["revision"] == 2
        assert _run(pg_env, tenant, lambda c: repo.read_bundle(c, cid))["policy.txt"] == b"keep\nself review\n"
        if not i:
            job = _run(pg_env, tenant, lambda c: peers.enqueue(c, services, tenant, cfg, primary, retry="again"))

"""Historical sampling freezes unique inputs and retains per-Dataset evidence."""
import copy
import os
from types import SimpleNamespace

import pytest

from team_replay.datasets.candidate_selection import sample_history
from team_replay.gateway import HostReplayGateway
from team_replay.hooks import AgentObservation
from team_skills.evolution.history import skill_payload
from team_skills.evolution.validation import TrueReplayValidator
from team_skills.library.publication_policy import full_ab_passed
from tests.support.replay import bundle, document


def case(number):
    result = copy.deepcopy(document()["cases"][0])
    result.update(case_id=f"case-{number}", query=f"Task {number}", skill_ids=["demo"])
    return result


def history(dataset_id, number):
    return {"dataset_id": dataset_id, "case": case(number)}


def test_history_samples_three_distinct_datasets_and_excludes_current_and_duplicates():
    rows = [history(f"dataset-{n}", n) for n in range(6)]
    rows.extend([history("duplicate", 1), history("current", 100)])
    before = copy.deepcopy(rows)
    selected = sample_history(rows, [case(100)], seed="fixed")
    assert len(selected) == 3
    assert len({row["dataset_id"] for row in selected}) == 3
    assert all(row["case"]["query"] != "Task 100" for row in selected)
    assert selected == sample_history(rows, [case(100)], seed="fixed")
    assert rows == before


def test_history_uses_remaining_unique_cases_when_fewer_datasets_exist():
    rows = [history("one", n) for n in range(4)]
    assert len(sample_history(rows, [], seed="fixed")) == 3
    assert len(sample_history(rows[:2], [], seed="fixed")) == 2
    assert sample_history([], [], seed="fixed") == []


def test_paused_ma_history_is_ineligible_without_rewriting_source_snapshots():
    from team_replay.datasets.candidate_selection import eligible_case
    item = case(1)
    item["provenance"]["source_runtime"] = {"type": "managed-agents", "connection_id": "paused"}
    before = copy.deepcopy(item)
    assert not eligible_case(item, {"active"})
    assert eligible_case(item, {"paused"})
    assert eligible_case(item, None)
    assert eligible_case(case(2), {"active"})
    assert item == before


@pytest.mark.postgres
@pytest.mark.skipif(not os.environ.get("TEAMEVOLVER_TEST_PG_DSN"), reason="isolated PostgreSQL required")
def test_acceptance_pins_history_and_excludes_experiments_and_other_skills(pg_env):
    from team_replay.datasets.candidate_selection import freeze_candidate_cases
    from team_replay.datasets.repository import DatasetRepository
    from team_replay.datasets.schema import make_document
    from tests.support.postgres import _run

    async def seed(conn):
        repo = DatasetRepository(pg_env.tx)
        for number in range(5):
            item = case(number)
            document = make_document(
                dataset_id=f"ds-{number}", name=f"Dataset {number}", skills=["demo"], cases=[item],
                source={"kind": "evolution"},
            )
            await repo.save(conn, tenant_id="default", document=document)
        item = case(20)
        await repo.save(conn, tenant_id="default", document=make_document(
            dataset_id="experiment", name="experiment", skills=["demo"], cases=[item],
        ))
        frozen = await freeze_candidate_cases(
            conn, pg_env.tx, tenant_id="default", candidate_id="candidate", skill_name="demo",
            detail={"replay_cases": [case(100), case(101)]}, seed="command", historical_count=3,
        )
        assert frozen["replay_sampling"]["historical_selected"] == 3
        assert len(frozen["replay_cases"]) == 5
        ids = {c["provenance"]["dataset_id"] for c in frozen["replay_cases"][2:]}
        assert "experiment" not in ids
        old = copy.deepcopy(frozen)
        edited = await repo.get(conn, next(iter(ids)))
        edited["cases"][0]["query"] = "Changed afterwards"
        document = {k: v for k, v in edited.items()
                    if k not in {"revision", "document_hash", "case_count", "ingested_at"}}
        await repo.save(conn, tenant_id="default", document=document, expected_revision=1)
        assert frozen == old
        assert all(c["query"] != "Changed afterwards" for c in frozen["replay_cases"])
        assert all(c["provenance"]["dataset_revision"] == 1 for c in frozen["replay_cases"])

    _run(pg_env, "default", seed)


@pytest.mark.asyncio
@pytest.mark.parametrize(("outcomes", "verdict", "dataset_verdicts", "target_problem"), [
    (("win", "win", "win"), "accept", ("accept", "accept", "accept"), None),
    (("win", "tie", "tie"), "accept", ("accept", "accept", "accept"), None),
    (("tie", "win", "tie"), "inconclusive", ("inconclusive", "accept", "accept"), None),
    (("win", "loss", "missing"), "reject", ("accept", "reject", "inconclusive"), None),
    (("win", "missing", "tie"), "inconclusive", ("accept", "inconclusive", "accept"), None),
    (("win", "unfinished", "tie"), "reject", ("accept", "reject", "accept"), None),
    (("win", "unfinished_no_tokens", "tie"), "reject", ("accept", "reject", "accept"), None),
    (("win", "tie", "tie"), "accept", ("accept", "accept", "accept"), "stale_history"),
    (("win", "tie", "tie"), "inconclusive", ("accept", "inconclusive", "accept"), "snapshot"),
])
async def test_full_ab_needs_source_improvement_and_every_regression_case_to_hold(
    outcomes, verdict, dataset_verdicts, target_problem,
):
    target = {"connection_id": "studio", "connection_revision": 7, "runtime_hash": "runtime",
              "binding_hash": "binding", "config_hash": "config"}
    cases = [case(n) for n in range(len(outcomes))]
    for index, item in enumerate(cases):
        item["materials"] = [{"path": "input.txt", "sha256": "sha", "size": 3}]
        item["provenance"].update(
            source_runtime={"type": "managed-agents", "connection_id": "studio"},
            dataset_id="current" if index == 0 else f"history-{index}",
            dataset_name=f"Dataset {index}", dataset_revision=1,
            replay_selection="current" if index == 0 else "historical",
        )
    job = {
        "job_id": "candidate", "skill_name": "demo",
        "candidate_skill": skill_payload("demo", bundle("demo")), "replay_cases": cases,
        "replay_sampling": {"historical_requested": 2, "historical_selected": 2},
        "runtime_validation_policy": {"required_runtimes": ["managed-agents"], "required_targets": [target]},
        "ma_records": {item["case_id"]: target for item in cases},
    }

    class FixtureHost:
        def resolve_replay_factory(self, runtime_type, source_session):
            class Session:
                def __init__(self, context):
                    self.context, self.turn = context, 0

                def send(self, message):
                    self.turn += 1
                    candidate = self.context.treatment.branch == "candidate"
                    if self.turn == 1:
                        self.index = int(message.split()[-1])
                    outcome = outcomes[self.index]
                    slower = (outcome == "win" and not candidate) or (outcome == "loss" and candidate)
                    incomplete = outcome.startswith("unfinished") and candidate
                    complete = self.turn >= (3 if slower else 1) and not incomplete
                    response = "Completed with evidence" if complete else "Working on the task"
                    metrics = {"tool_call_count": 1}
                    if not candidate or outcome not in {"missing", "unfinished_no_tokens"}:
                        metrics["total_tokens"] = 10
                    bad_snapshot = target_problem == "snapshot" and candidate and self.index == 1
                    snapshot = {"session_id": self.context.request_id, "agent_id": "agent", "agent_version": "5",
                                "environment_id": "env", "environment_config_sha256": "env-hash",
                                "agent_execution_config_sha256": "different-agent-config" if bad_snapshot else "same",
                                "materials": list(self.context.materials)}
                    return AgentObservation(response, metrics=metrics, execution_snapshot=snapshot)

                def close(self):
                    pass

            class Factory:
                revision = "fixture-v1"

                def open(self, context):
                    return Session(context)

            return Factory()

        def judge_harness(self):
            return {}

    def judge(**kwargs):
        complete = kwargs["interactions"][-1]["response"].startswith("Completed")
        return {
            "judge": "model", "all_satisfied": complete,
            "items": [{**item, "satisfied": complete, "status": "passed" if complete else "failed",
                       "evidence": "Observed completion" if complete else "Agent reports it is still working"}
                      for item in kwargs["checklist"]],
            "positive_observations": ["Completed"] if complete else [],
        }

    validator = TrueReplayValidator(HostReplayGateway(
        FixtureHost(), judge, lambda **kwargs: "Please continue",
    ))
    config = {"concurrency": 2, "max_interactions": 4}
    result = await validator(job, config)
    if target_problem == "snapshot":
        assert result["datasets"][1]["result"]["comparison"]["cases"][0]["basis"] == "execution_target_unverified"
    assert result["verdict"] == verdict
    assert full_ab_passed(result) == (verdict == "accept")
    assert result["completed"] == result["total"] == len(cases)
    assert [dataset["result"]["verdict"] for dataset in result["datasets"]] == list(dataset_verdicts)
    for index, (dataset, outcome) in enumerate(zip(result["datasets"], outcomes, strict=True)):
        assert len(dataset["result"]["cases"]) == dataset["total"]
        expected_winner = {
            "win": "candidate", "loss": "baseline", "tie": "tie", "missing": "inconclusive",
            "unfinished": "baseline", "unfinished_no_tokens": "baseline",
        }[outcome]
        if target_problem == "snapshot" and index == 1:
            expected_winner = "inconclusive"
        assert dataset["result"]["comparison"]["winner"] == expected_winner
        if outcome == "tie":
            for metric in ("interaction_turns", "tool_call_count", "total_tokens"):
                assert dataset["result"]["efficiency"]["dimensions"][metric]["winner"] == "tie"
    if verdict == "accept":
        assert result["runtime_gate"]["status"] == "passed"
        assert result["runtime_gate"]["target_matrix"]["studio"] == {
            "status": "accepted", "accepted": True, **{k: v for k, v in target.items() if k != "connection_id"},
        }
    if verdict == "accept" and outcomes == ("win", "tie", "tie"):
        cached = {value["case_id"]: value for value in result["window_results"].values()}
        if target_problem == "stale_history":
            cached["case-1"]["target_validation"]["studio"]["runtime_hash"] = "stale"
        cache_only = TrueReplayValidator(SimpleNamespace(evaluate=lambda *_: pytest.fail("Already executed")))
        cached_result = await cache_only(job, config, cached=cached)
        assert full_ab_passed(cached_result) == (target_problem != "stale_history")
        if target_problem == "stale_history":
            assert cached["case-1"]["target_validation"]["studio"]["runtime_hash"] == "stale"
    for pair, outcome in zip(result["cases"], outcomes, strict=True):
        baseline, candidate = pair["baseline"], pair["candidate"]
        assert len(baseline["interactions"]) == (3 if outcome == "win" else 1)
        candidate_turns = 4 if outcome.startswith("unfinished") else 3 if outcome == "loss" else 1
        assert len(candidate["interactions"]) == candidate_turns
        assert baseline["checklist_report"]["all_satisfied"]
        assert candidate["checklist_report"]["all_satisfied"] == (not outcome.startswith("unfinished"))

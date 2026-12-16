"""Candidate execution completion, external blocks and archived judge retries."""
import copy
from dataclasses import replace

import pytest

from team_replay.contracts import skill_job_from_spec
from team_replay.gateway import HostReplayGateway
from team_replay.hooks import AgentObservation
from team_replay.repository import reusable_execution
from team_replay.runner import evaluate_spec
from team_skills.evolution.validation import TrueReplayValidator
from team_skills.library.publication_policy import full_ab_passed
from tests.support.replay import Host, judge, spec


def light_job():
    job = skill_job_from_spec(spec())
    job["validation_method"] = "candidate_execution"
    job["validation_scope"] = "完成指定任务"
    item = copy.deepcopy(job["replay_cases"][0])
    job["replay_cases"] = []
    for index in range(3):
        case = copy.deepcopy(item)
        case["case_id"] = f"case-{index}"
        job["replay_cases"].append(case)
    return job


@pytest.mark.asyncio
async def test_one_candidate_completes_without_baseline_or_efficiency_metrics():
    host = Host(metrics=False)
    result = await TrueReplayValidator(HostReplayGateway(host, judge))(
        light_job(), {"max_interactions": 20},
    )
    assert result["verdict"] == "accept"
    assert result["basic_validation"]["status"] == "passed"
    assert result["candidate_completed"] == 1 and result["ab_completed"] == 0
    assert result["ab_verdict"] == "inconclusive"
    assert result["completed"] == 1 and result["total"] == 3
    assert [c.treatment.branch for c in host.contexts] == ["candidate"]
    assert len(host.closed) == 1


@pytest.mark.asyncio
async def test_matching_completed_pair_is_reused_even_if_baseline_failed():
    full = evaluate_spec(spec(), host=Host(), judge=judge)
    pair = full["cases"][0]
    pair["baseline"].update(completed=False, status="failed", error="Baseline timeout")
    full.update(case_id="case-2", verdict="inconclusive")
    host = Host()
    result = await TrueReplayValidator(HostReplayGateway(host, judge))(
        light_job(), {}, cached={"case-2": full},
    )
    assert result["verdict"] == "accept" and result["candidate_completed"] == 1
    assert result["ab_verdict"] == "inconclusive"
    assert host.contexts == []


@pytest.mark.asyncio
async def test_only_baseline_completion_does_not_count_as_candidate_completion():
    value = evaluate_spec(spec(), host=Host(), judge=judge)
    for pair in value["cases"]:
        pair["candidate"].update(completed=False, ok=False)
    host = Host()
    job = light_job()
    result = await TrueReplayValidator(HostReplayGateway(host, judge))(
        {**job, "replay_cases": job["replay_cases"][:1]}, {}, cached={"case-0": value},
    )
    assert result["candidate_completed"] == 0 and result["verdict"] == "inconclusive"
    assert host.contexts == []


def test_missing_authorization_stops_after_the_original_query_without_leaking_checks():
    prompts = []

    class BlockedHost(Host):
        def resolve_replay_factory(self, *_):
            class Session:
                def send(self, message):
                    prompts.append(message)
                    return AgentObservation("The source needs authorization")

                def close(self):
                    pass

            class Factory:
                def open(self, context):
                    return Session()
            return Factory()

    def blocked(**kwargs):
        return {
            "judge": "model", "all_satisfied": False,
            "items": [{**r, "satisfied": False, "evidence": "Authorization required"} for r in kwargs["checklist"]],
            "external_blocked": True, "blocking_conditions": ["Source permission unavailable"],
        }

    pinned = replace(spec(), metadata={"validation_method": "candidate_execution"})
    result = evaluate_spec(pinned, host=BlockedHost(), judge=blocked,
                           feedback=lambda **_: pytest.fail("No repeated authorization simulation"))
    assert prompts == [pinned.cases[0]["query"]]
    assert result["cases"][0]["candidate"]["external_blocked"]
    assert result["cases"][0]["candidate"]["status"] == "external_blocked"


@pytest.mark.asyncio
async def test_judge_retry_uses_archived_result_without_new_agent_session():
    host = Host()

    def unavailable(**kwargs):
        return {"judge": "unavailable", "items": []}

    job = light_job()
    first = await TrueReplayValidator(HostReplayGateway(host, unavailable))(job, {})
    assert first["cases"][0]["candidate"]["status"] == "assessment_pending"
    assert len(host.contexts) == len(job["replay_cases"])  # No retry opens a new Agent Session during the outage.
    host.contexts.clear()
    result = await TrueReplayValidator(HostReplayGateway(host, judge))(
        job, {}, cached={"case-0": first["window_results"]["recent:case-0"]},
    )
    assert result["candidate_completed"] == 1 and result["verdict"] == "accept"
    assert not host.contexts


@pytest.mark.asyncio
@pytest.mark.parametrize("recovery", ["fresh", "checkpoint", "flaky"])
async def test_recovered_judge_continues_unfinished_case_in_fresh_ab_sessions(recovery):
    attempts = {}

    class FollowupHost(Host):
        def resolve_replay_factory(self, *_):
            host = self

            class Session:
                def __init__(self, context):
                    self.context = context
                    self.prompts = []

                def send(self, message):
                    self.prompts.append(message)
                    complete = self.context.treatment.branch == "candidate" or len(self.prompts) == 2
                    return AgentObservation("Delivered" if complete else "Working",
                                            metrics={"tool_call_count": 1, "total_tokens": 10})

                def close(self):
                    host.closed.append(self.context.request_id)

            class Factory:
                def open(self, context):
                    session = Session(context)
                    host.contexts.append(session)
                    return session

            return Factory()

    host = FollowupHost()

    def recovered(**kwargs):
        response = kwargs["interactions"][-1]["response"]
        attempts[response] = attempts.get(response, 0) + 1
        if response == "Delivered":
            return judge(**kwargs)
        outage_attempts = {"fresh": {1, 2}, "checkpoint": set(), "flaky": {1, 2, 4, 5}}
        if attempts[response] in outage_attempts[recovery]:
            return {"judge": "unavailable"}
        return {"judge": "model", "items": [{**item, "satisfied": False, "evidence": "No delivery yet"}
                                           for item in kwargs["checklist"]]}

    job = skill_job_from_spec(spec())
    checkpoints = {}

    async def checkpoint(case, result):
        checkpoints[case["case_id"]] = result

    if recovery == "checkpoint":
        def unavailable(**kwargs):
            if kwargs["interactions"][-1]["response"] == "Working":
                return {"judge": "unavailable"}
            return judge(**kwargs)

        await TrueReplayValidator(HostReplayGateway(host, unavailable))(
            job, {"max_interactions": 3}, on_case=checkpoint, execution_id="previous-attempt",
        )
        assert next(iter(checkpoints.values()))["cases"][0]["baseline"]["status"] == "assessment_pending"

    validator = TrueReplayValidator(HostReplayGateway(host, recovered, lambda **_: "Please finish"))
    result = await validator(
        job, {"max_interactions": 3}, cached=checkpoints, on_case=checkpoint, execution_id="current-attempt",
    )
    assert len(host.contexts) == len(set(host.closed)) == 4
    if recovery == "flaky":
        assert result["cases"][0]["baseline"]["status"] == "assessment_pending"
        resumed = await validator(
            job, {"max_interactions": 3}, cached=checkpoints, on_case=checkpoint, execution_id="current-attempt",
        )
        assert resumed["cases"][0]["baseline"]["status"] == "execution_incomplete"
        assert len(host.contexts) == 4 and not full_ab_passed(resumed)
        return
    assert full_ab_passed(result)
    assert {s.context.treatment.branch for s in host.contexts[:2]} == {"baseline", "candidate"}
    assert {s.context.treatment.branch for s in host.contexts[2:]} == {"baseline", "candidate"}
    pair = next(iter(checkpoints.values()))["cases"][0]
    assert [turn["prompt"] for turn in pair["baseline"]["interactions"]] == [
        job["replay_cases"][0]["query"], "Please finish",
    ]
    assert {pair[b]["request_id"] for b in ("baseline", "candidate")} == {
        session.context.request_id for session in host.contexts[2:]
    }


@pytest.mark.parametrize("limit", [1, 4])
@pytest.mark.parametrize("prior", ["assessment_pending", "external_blocked"])
def test_recovered_judge_does_not_count_interrupted_baseline_as_finished(limit, prior):
    host = Host()
    pinned = spec()

    def initial(**kwargs):
        if kwargs["interactions"][0]["metrics"]["total_tokens"] == 20:
            if prior == "external_blocked":
                return {
                    "judge": "model", "all_satisfied": False, "external_blocked": True,
                    "blocking_conditions": ["Large preview could not be opened"],
                    "items": [{**item, "satisfied": False, "evidence": "Large preview could not be opened"}
                              for item in kwargs["checklist"]],
                }
            return {"judge": "unavailable", "items": []}
        return judge(**kwargs)

    original = HostReplayGateway(host, initial).evaluate(pinned, max_interactions=limit)
    assert original["cases"][0]["baseline"]["status"] == prior
    host.contexts.clear()

    def recovered(**kwargs):
        return {
            "judge": "model", "all_satisfied": False,
            "items": [{**item, "satisfied": False, "evidence": "delivery omitted required detail"}
                      for item in kwargs["checklist"]],
        }

    reassessed = HostReplayGateway(host, recovered).rejudge(
        pinned, case_index=0, result=original, retry_external_blocked=prior == "external_blocked",
    )
    baseline = reassessed["cases"][0]["baseline"]
    assert baseline["checklist_report"]["judge"] == "model"
    assert not host.contexts
    if limit == 4:
        assert baseline["status"] == "execution_incomplete"
        assert reassessed["comparison"]["winner"] == "inconclusive"
        assert reassessed["verdict"] == "inconclusive" and not reassessed["accepted"]
        assert not reusable_execution(reassessed, full_ab=True)
    else:
        assert baseline["status"] == "checklist_incomplete"
        assert baseline["stop_reason"] == "interaction_limit"
        assert reassessed["comparison"]["winner"] == "candidate"


def test_unavailable_rejudge_retains_last_evidenced_blocker():
    host = Host()
    pinned = spec()

    def initial(**kwargs):
        if kwargs["interactions"][0]["metrics"]["total_tokens"] == 20:
            return {
                "judge": "model", "external_blocked": True,
                "blocking_conditions": ["Sandbox writes failed with ENOSPC"],
                "items": [{**item, "satisfied": False, "evidence": "Native tool returned ENOSPC"}
                          for item in kwargs["checklist"]],
            }
        return judge(**kwargs)

    result = HostReplayGateway(host, initial).evaluate(pinned, max_interactions=4)
    original = result["cases"][0]["baseline"]
    host.contexts.clear()
    attempted = HostReplayGateway(host, lambda **_: {"judge": "unavailable"}).rejudge(
        pinned, case_index=0, result=result, retry_external_blocked=True,
    )
    baseline = attempted["cases"][0]["baseline"]
    assert baseline["checklist_report"] == original["checklist_report"]
    assert baseline["status"] == baseline["stop_reason"] == "external_blocked"
    assert baseline["assessment_retry"]["error_code"] == "REPLAY_JUDGE_UNAVAILABLE"
    assert attempted["comparison"]["basis"] == "execution_externally_blocked"
    assert not attempted["accepted"] and not host.contexts


def test_rejudge_final_delivery_only_uses_the_latest_round_and_prior_report():
    original = spec()
    case = copy.deepcopy(original.cases[0])
    case["provenance"]["evaluation_scope"] = "final_delivery"
    pinned = replace(original, cases=(case,), metadata={"validation_method": "candidate_execution"})
    assessments = []

    def interrupted(**kwargs):
        assessments.append(kwargs)
        if len(assessments) == 1:
            return {"judge": "model", "items": [{**item, "satisfied": False, "evidence": "Not yet delivered"}
                                               for item in kwargs["checklist"]]}
        return {"judge": "unavailable"}

    host = Host()
    result = HostReplayGateway(host, interrupted, lambda **_: "Please finish").evaluate(pinned, max_interactions=3)
    assert result["cases"][0]["candidate"]["status"] == "assessment_pending"

    def recover(**kwargs):
        assert [interaction["prompt"] for interaction in kwargs["interactions"]] == ["Please finish"]
        assert kwargs["messages"] == []
        assert kwargs["harness"]["previous_checklist_report"]["rounds"] == 1
        return judge(**kwargs)

    archived = HostReplayGateway(host, recover).rejudge(pinned, case_index=0, result=result)
    assert archived["cases"][0]["candidate"]["completed"] and len(host.contexts) == 1

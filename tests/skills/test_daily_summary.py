import asyncio
import json
from copy import deepcopy

from team_replay.history import report_replay
from team_skills.evolution.daily_summary import summarize


def _run():
    def side(status, passed):
        items = [{"id": str(i), "text": f"要求 {i}", "satisfied": value, "evidence": f"观察结果 {i}: {value}"}
                 for i, value in enumerate(passed)]
        return {"status": status, "ok": True, "checklist_report": {
            "judge": "model", "total": len(items), "satisfied_count": sum(passed), "items": items,
        }}

    return {
        "run_id": "replay", "subject_id": "demo", "created_at": "start", "finished_at": "end",
        "input": {"job": {"candidate_revision": 2, "baseline_ref": {"revision": 7},
                          "replay_cases": [{"case_id": "case"}]}},
        "result": {"status": "evaluated", "verdict": "inconclusive", "comparison": {
            "winner": "inconclusive", "basis": "neither_completed_checklist",
        }, "cases": [{"baseline": side("checklist_incomplete", [True, False, True, False]),
                      "candidate": side("checklist_incomplete", [False, False, True, True])}]},
    }


def test_report_excludes_unfinished_unverified_and_unjudged_pairs():
    record = _run()
    projected = report_replay(record)
    assert projected is not None
    assert projected["baseline_versions"] == {"demo": 7}
    for key, value in {"finished_at": None, "result": {"status": "running"}}.items():
        assert report_replay({**record, key: value}) is None
    insufficient = deepcopy(record)
    insufficient["result"]["comparison"]["basis"] = "inputs_unverified"
    assert report_replay(insufficient) is None
    blocked = deepcopy(record)
    candidate = blocked["result"]["cases"][0]["candidate"]
    candidate["checklist_report"]["external_blocked"] = True
    assert report_replay(blocked) is None
    missing = deepcopy(record)
    missing["result"]["cases"][0]["baseline"]["checklist_report"]["items"][0]["evidence"] = ""
    assert report_replay(missing) is None


def test_model_summary_retries_uncited_output_and_assigns_categories_from_evidence():
    class Model:
        calls = 0

        async def chat(self, messages, **kwargs):
            self.calls += 1
            observations = json.loads(messages[1]["content"])
            if self.calls == 1:
                return '{"groups":[{"title":"编造的证据","finding":"编造的结论","references":[999]}]}'
            return json.dumps({"groups": [
                {"title": row["requirement"], "finding": "基于两侧输出形成的结论", "references": [row["reference"]]}
                for row in observations
            ]})

    model = Model()
    result = asyncio.run(summarize(model, [report_replay(_run())]))
    assert model.calls == 2
    assert {category: groups[0]["title"] for category, groups in result.items()} == {
        "regressed": "要求 0", "unresolved": "要求 1", "retained": "要求 2", "improved": "要求 3",
    }
    assert result["retained"][0]["case_count"] == 1
    assert result["regressed"][0]["evidence"][0] == {
        "case": "demo", "run_id": "replay", "case_id": "case", "requirement": "要求 0",
        "before": "观察结果 0: True", "after": "观察结果 0: False",
    }


def test_aggregate_pairs_keep_their_archived_case_ids_and_require_complete_evidence():
    record = _run()
    record["input"]["job"]["replay_cases"].append({"case_id": "second"})
    result = record["result"]
    pair = result["cases"][0]
    result["cases"] = [{**pair, "evidence_window": cid} for cid in ("case", "second")]
    result["comparison"] = {"winner": "inconclusive", "basis": "incomplete_case_evidence", "cases": [
        {"case_id": cid, "winner": "inconclusive", "basis": "neither_completed_checklist"}
        for cid in ("case", "second")
    ]}
    assert [case["case_id"] for case in report_replay(record)["cases"]] == ["case", "second"]
    result["comparison"]["cases"][1]["basis"] = "inputs_unverified"
    assert report_replay(record) is None

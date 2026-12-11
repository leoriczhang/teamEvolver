from copy import deepcopy

from team_replay.history import report_replay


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

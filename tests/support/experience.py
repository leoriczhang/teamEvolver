def accept_cited_experience(payload):
    """Stub the evidence reviewer in tests focused on extraction and batching."""
    return {"checks": [{"id": note["id"], "scope": "owned", "basis": payload["skill_md"],
                       "evidence": "supported", "quality": "actionable"}
                       for note in payload["notes"]]}


def approve_test_sessions(payload):
    """Stub admission for fixtures testing the distillation that follows it."""
    return {"admissions": [
        {"case": case["case"], "turn": turn["turn"], "quote": turn["text"], "kind": "praise"}
        for case in payload["experience_cases"] for turn in case["followups"]
        if turn["text"] == "这版做得很好"
    ]}

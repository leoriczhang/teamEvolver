"""Compare replay inputs independently of the checklist they are evaluated against."""

from unicodedata import normalize

from .._util import stable_hash
from .historical_inputs import archived_user_text


def task_keys(case):
    p = case.get("provenance") or {}
    turn = p.get("turn_num") or 1
    hashes = sorted({m["sha256"] for m in case.get("materials", []) if m.get("sha256")})
    if any(not m.get("sha256") for m in case.get("materials", [])):
        return set()
    keys = {("archive", p["session_id"], turn, tuple(hashes))} if p.get("session_id") else set()
    refs = p.get("request_sources") or []
    # A synthesized Query can be rephrased; a full archived request is a
    # stronger identity than a model's chosen quotation or a topic name.
    snapshot = p.get("session_snapshot") or {}
    turns = (snapshot.get("turns") or []) if snapshot.get("session_id") in {None, p.get("session_id")} else []
    if type(turn) is int and 0 < turn <= len(turns) and isinstance(turns[turn - 1], dict):
        original = archived_user_text(turns[turn - 1])
    else:
        original = ""
    if refs and not any(ref.get("turn") == turn for ref in refs if isinstance(ref, dict)):
        original = ""
    if p.get("required_input_sources"):
        original = ""  # Additional task inputs are part of the replay identity.
    for text in (original, case.get("query") or ""):
        value = " ".join(normalize("NFC", text).split())
        if value:
            keys.add(("input", stable_hash([value, hashes])))
    return keys


def unique_source_cases(cases):
    accepted, seen, duplicates = [], {}, []
    for case in cases:
        keys = task_keys(case)
        representative = next((seen[key] for key in sorted(keys) if key in seen), None)
        if representative:
            p = case["provenance"]
            duplicates.append({
                "session_id": p.get("session_id"), "native_session_id": p.get("native_session_id"),
                "reason": "duplicate_source_input", "source_case_id": case["case_id"],
                "representative_case_id": representative,
                "candidate_source": p.get("candidate_source", {}),
            })
        else:
            accepted.append(case)
            seen.update(dict.fromkeys(keys, case["case_id"]))
    return accepted, duplicates

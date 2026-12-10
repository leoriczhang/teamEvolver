"""Keep repeatable failures in executed Skill files visible to the planner."""

import json
import re
from collections import defaultdict

from team_skills.evolution.session_processing import independent_session_id
from teamEvolver.prompt_runtime import selected as selected_prompt
from teamEvolver.prompts.skills.failure_repair import OWNED_FAILURE_SYSTEM

_FRAME = re.compile(r'(?m)^\s*File "([^"]+)", line \d+')
_EXCEPTION = re.compile(r"(?m)^([\w.]+(?:Error|Exception)):\s*([^\n]+)")


def repeated_owned_failures(name, sessions, editable):
    """Tie structured failure receipts to both an executed path and an owned stack frame."""
    prefix = f"/mnt/skills/{name}/"
    groups = defaultdict(dict)
    for session in sessions:
        source = independent_session_id(session)
        turns = session.get("turns") or []
        requests = [t["prompt_text"].strip()[:600] for t in turns
                    if isinstance(t.get("prompt_text"), str) and t["prompt_text"].strip()]
        if not source or not requests:
            continue
        for index, turn in enumerate(turns):
            for step in (turn, *(turn.get("agent_threads") or [])):
                calls = {c.get("id"): c.get("function") or {} for c in step.get("tool_calls") or []}
                for receipt in step.get("tool_results") or []:
                    body = str(receipt.get("content") or "")
                    if "Traceback (most recent call last):" not in body:
                        continue
                    frames = [p[len(prefix):] for p in _FRAME.findall(body) if p.startswith(prefix)]
                    frames = [p for p in dict.fromkeys(frames) if p in editable]
                    errors = _EXCEPTION.findall(body)
                    call_id = receipt.get("tool_call_id")
                    call = calls.get(call_id)
                    if not (frames and errors and call_id and call):
                        continue
                    # Require the executed entrypoint, not a grep/read of a Skill path.
                    args = call.get("arguments") or {}
                    try:
                        args = json.loads(args) if isinstance(args, str) else args
                    except ValueError:
                        continue
                    if not isinstance(args, dict):
                        continue
                    command = str(args.get("command") or "")
                    entry = frames[0]
                    if not re.search(r'(?:python[\w./-]*|A2V_PYTHON)["\'}]*\s+["\']?'
                                     + re.escape(prefix + entry) + r'(?=["\'\s]|$)', command):
                        continue
                    error_type, message = errors[-1]
                    key = (entry, frames[-1], error_type, message.strip()[:240])
                    groups[key].setdefault(source, {
                        "session_id": session["session_id"], "call_id": call_id,
                        "event_id": receipt.get("event_id"),
                        "user_requests": requests[:2] + requests[-2:] if len(requests) > 4 else requests,
                        "failure_turn": index + 1,
                        "nearby_interaction": [
                            {"turn": offset + 1,
                             "user": str(turns[offset].get("prompt_text") or "")[:600],
                             "agent": str(turns[offset].get("response_text") or "")[-650:]}
                            for offset in range(max(0, index - 1), min(len(turns), index + 3))
                        ],
                        "traceback_tail": body.rstrip()[-1050:],
                        "final_response_excerpt": str((turns[-1] if turns else {}).get("response_text") or "")[-650:],
                    })
    return [
        {"entry_file": entry, "failure_file": failure, "exception": f"{kind}: {message}",
         "evidence": list(by_source.values())[:4]}
        for (entry, failure, kind, message), by_source in groups.items() if len(by_source) >= 2
    ][:4]


async def plan_owned_failure(llm, name, current, findings, *, call_options, trace_kwargs, source_prompt_context=""):
    """Ask the model to attribute user impact and propose a bounded source edit."""
    files = current.get("_editable_bundle_files") or {}
    selected = sorted({f[k] for f in findings for k in ("entry_file", "failure_file")})
    selected = {path: files[path] for path in selected if len(files[path]) <= 24_000}
    if not selected or sum(map(len, selected.values())) > 60_000:
        return None
    raw = await llm.chat([
        {"role": "system", "content": selected_prompt("failure_repair", OWNED_FAILURE_SYSTEM)},
        {"role": "user", "content": json.dumps(
            {"skill": name, "repeated_failures": findings, "current_files": selected,
             **({"ma_prompt_context": source_prompt_context} if source_prompt_context else {})}, ensure_ascii=False)},
    ], **call_options, **trace_kwargs)
    try:
        text = (raw or "").strip()
        if text.startswith("```") and text.endswith("```"):
            text = text.partition("\n")[2][:-3]
        decision = json.loads(text)
        if not isinstance(decision, dict) or decision.get("action") != "improve_skill":
            return None
        ids = decision.get("supporting_session_ids")
        edits = decision.get("edits")
        reason = decision.get("rationale")
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            return None
        cited = set(ids)
        if not any(len(cited & {e["session_id"] for e in f["evidence"]}) >= 2 for f in findings):
            return None
        if not isinstance(edits, list) or not 1 <= len(edits) <= 8 or not isinstance(reason, str) or not reason.strip():
            return None
        revised = dict(selected)
        for edit in edits:
            path, old, new = (edit[k] for k in ("path", "old", "new"))
            if not all(isinstance(v, str) for v in (path, old, new)) or not old or not new or old == new:
                return None
            if path not in revised or revised[path].count(old) != 1 or len(new) > 8000:
                return None
            revised[path] = revised[path].replace(old, new, 1)
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    changes = [{"path": path, "operation": "upsert", "content": body, "reason": reason.strip()}
               for path, body in revised.items() if body != selected[path]]
    if not changes:
        return None
    return {
        "action": "improve_skill", "rationale": reason.strip(),
        "_owned_failure_repair": True,
        "skill": {**current, "file_changes": changes},
        "evidence_classification": {"team_skill": [{
            "evidence": reason.strip(), "supporting_session_ids": sorted(cited),
        }]},
        "agent_audit": [{"type": "owned_failure_source_repair", "session_ids": sorted(cited),
                         "files": [change["path"] for change in changes]}],
    }

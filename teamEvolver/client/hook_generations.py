"""Join local Agent hooks by session and native turn ID."""

import json
import time

from .local import atomic_json, profile_key, read_json
from .transcripts import MAX_PAYLOAD, Turn, obj

EVENTS = {
    "beforeSubmitPrompt": "prompt", "UserPromptSubmit": "prompt",
    "preToolUse": "call", "PreToolUse": "call",
    "postToolUse": "result", "PostToolUse": "result",
    "postToolUseFailure": "failure", "PostToolUseFailure": "failure",
    "afterAgentResponse": "response", "AgentResponse": "response",
    "stop": "stop", "Stop": "stop",
}


def record(profile, cfg, rule, ident, generation, event, *, queue, marker, authorized_cwd,
           runtime="cursor", now=None):
    kind = EVENTS.get(event.get("hook_event_name"))
    if not kind or event.get("agent_id") or event.get("subagent_id"):
        return False
    now = time.time() if now is None else now
    base = profile_key(profile) / f"{runtime}-generations"
    source = base / f"{marker}.json"
    doc = read_json(source, {})
    if not doc:
        if kind != "prompt" or not isinstance(event.get("prompt"), str) or not event["prompt"].strip():
            return False
        # Keep incomplete prompt state bounded as well as the general capture queue.
        for entry in base.glob("*.json"):
            if now - entry.stat().st_mtime > 72 * 60 * 60:
                entry.unlink(missing_ok=True)
        if sum(1 for _ in base.glob("*.json")) >= 500:
            return False
        doc = {"id": ident, "generation": generation, "cwd": authorized_cwd, "start": now,
               "prompt": event["prompt"], "calls": {}, "results": {}, "response": "", "completed": 0}
    if doc.get("cwd") != authorized_cwd or doc.get("discarded"):
        return False
    if kind == "prompt":
        # Reusing a generation ID for a different prompt is ambiguous.
        if doc["prompt"] != event.get("prompt"):
            doc["discarded"] = True
    elif kind in {"call", "result", "failure"}:
        call_id, tool = event.get("tool_use_id"), event.get("tool_name")
        if not isinstance(call_id, str) or not call_id or not isinstance(tool, str) or not tool:
            doc["discarded"] = True
        else:
            args = event.get("tool_input")
            prior = doc["calls"].get(call_id)
            if prior and prior[0] != tool:
                doc["discarded"] = True
            elif kind == "call" or args is not None or not prior:
                doc["calls"][call_id] = [tool, args]
            if kind != "call":
                failed = kind == "failure"
                content = event.get("error") if failed else event.get("tool_output")
                if content is None:
                    doc["discarded"] = True
                else:
                    doc["results"][call_id] = [content, failed]
            elif doc.get("response"):
                # An intermediate assistant message before a new tool is not a final answer.
                doc["response"] = ""
    elif kind == "response":
        if isinstance(event.get("text"), str) and event["text"].strip():
            doc["response"] = event["text"]
    elif kind == "stop":
        if event.get("status") == "completed":
            doc["completed"] = now
            if runtime == "zcode":
                doc["response"] = event["text"]
                doc["tool_count"] = event["tool_count"]
        else:
            doc["discarded"] = True
    if len(json.dumps(doc, ensure_ascii=False, allow_nan=False).encode()) > MAX_PAYLOAD:
        doc = {"discarded": True}
    atomic_json(source, doc)
    if doc.get("completed") and not doc.get("discarded"):
        return queue(profile, cfg, runtime, source, ident, rule, turn_key=generation)
    return kind != "stop" and not doc.get("discarded")


def parse(source, ident, generation):
    doc = read_json(source, {})
    if doc.get("id") != ident or doc.get("generation") != generation or doc.get("discarded"):
        return []
    turn = Turn(generation, doc["start"], doc["cwd"], [doc["prompt"]], doc["response"],
                completed=doc["completed"])
    for call_id, (name, args) in obj(doc.get("calls")).items():
        turn.call(call_id, name, args)
    for call_id, (result, error) in obj(doc.get("results")).items():
        turn.result(call_id, result, error)
    count = doc.get("tool_count", len(turn.calls))
    return [turn] if (turn.response and turn.completed and len(turn.calls) == count
                      and set(turn.calls) == set(turn.results)) else []

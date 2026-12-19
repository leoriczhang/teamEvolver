"""Project the native ZCode 4.2.1 hook events into the local turn inbox."""

from . import transcripts


def event_payload(event):
    kind = event.get("hook_event_name")
    payload = {
        "UserPromptSubmit": {"hook_event_name": "UserPromptSubmit", "prompt": event.get("prompt")},
        "PreToolUse": {"hook_event_name": "PreToolUse"},
        "PostToolUse": {"hook_event_name": "PostToolUse"},
        "PostToolUseFailure": {"hook_event_name": "PostToolUseFailure", "error": event.get("error")},
    }.get(kind)
    if kind == "Stop":
        answer, count = event.get("responseText"), event.get("toolCallCount")
        if not isinstance(answer, str) or not answer.strip() or type(count) is not int or count < 0:
            return None
        return {"hook_event_name": "Stop", "status": "completed", "text": answer, "tool_count": count}
    if payload is None:
        return None
    if kind != "UserPromptSubmit":
        payload.update({key: event.get(key) for key in ("tool_name", "tool_use_id", "tool_input")})
    if kind == "PostToolUse":
        result = event.get("tool_response")
        wrapped = transcripts.obj(result)
        if isinstance(wrapped.get("content"), (list, str)):
            result = transcripts.text_blocks(wrapped["content"])
        elif isinstance(wrapped.get("output"), str):
            result = wrapped["output"]
        payload["tool_output"] = result
    return payload

"""Kimi Code 2.x main-agent wire journal adapter."""

from pathlib import Path

from . import transcripts as tx
from .local import read_json


def wire_path(path, ident, root=None):
    path = Path(path)
    if path.name != "wire.jsonl" or path.parent.name != "main" or path.parents[1].name != "agents":
        return None
    if path.parents[2].name != ident:
        return None
    if root is not None:
        if not path.is_relative_to(root) or len(path.relative_to(root).parts) != 5:
            return None
    return path


def parse(path, rows, ident):
    path = wire_path(path, ident)
    if path is None:
        return []
    state_file = path.parents[2] / "state.json"
    if state_file.is_symlink() or not state_file.is_file() or state_file.stat().st_size > 1024 * 1024:
        return []
    state = tx.obj(read_json(state_file, {}))
    cwd = state.get("cwd")
    if (state.get("id") != ident or state.get("version") != 2 or state.get("clientKind") != "cli"
            or not isinstance(cwd, str) or not Path(cwd).is_absolute()):
        return []

    turns, active, step_text, final_steps = [], {}, {}, set()
    call_parents = {}
    local = False
    for row in rows:
        if row.get("agentId") != "main":
            continue
        kind, at = row.get("type"), tx.timestamp(row.get("time"))
        if kind == "environment.set_binding":
            local = row.get("environmentId") == "local"
            active.clear()
            step_text.clear()
            final_steps.clear()
            call_parents.clear()
        if not local:
            continue
        if kind == "turn.prompt" and tx.obj(row.get("origin")).get("kind") == "user":
            native_id, prompt = row.get("turnId"), tx.text_blocks(row.get("input"))
            if type(native_id) is int and native_id >= 0 and prompt and at:
                key = str(native_id)
                if key in active:
                    active[key] = None
                else:
                    active[key] = tx.Turn(key, at, cwd, [prompt])
        elif kind == "context.append_loop_event":
            event = tx.obj(row.get("event"))
            event_type, call_id = event.get("type"), event.get("toolCallId")
            if event_type == "tool.result":
                parent = event.get("parentUuid")
                pair = call_parents.get(parent) if isinstance(parent, str) else None
                if pair and pair[1] == call_id and (turn := active.get(pair[0])):
                    result = tx.obj(event.get("result"))
                    if "output" in result or "error" in result or result.get("isError"):
                        output = result.get("output", result.get("error", result.get("message", "")))
                        if isinstance(output, list):
                            output = tx.text_blocks(output)
                        turn.result(call_id, output, bool(result.get("error") or result.get("isError")))
                continue
            key = str(event.get("turnId"))
            if not (turn := active.get(key)):
                continue
            if event_type == "step.begin":
                step_text[key] = []
                final_steps.discard(key)
            elif event_type == "tool.call":
                turn.call(call_id, event.get("name"), event.get("args", event.get("argsRaw")))
                uuid = event.get("uuid")
                if isinstance(uuid, str):
                    call_parents[uuid] = key, call_id
            elif event_type == "content.part":
                part = tx.obj(event.get("part"))
                if part.get("type") == "text" and isinstance(part.get("text"), str):
                    step_text.setdefault(key, []).append(part["text"])
            elif event_type == "step.end" and event.get("finishReason") == "end_turn":
                final_steps.add(key)
        elif kind == "turn.ended":
            key = str(row.get("turnId"))
            turn = active.pop(key, None)
            if turn and key in final_steps and row.get("reason") == "completed" and at >= turn.start:
                turn.response = "\n".join(step_text.get(key, []))
                turn.completed = at
                if turn.response and set(turn.calls) <= set(turn.results):
                    turns.append(turn)
            final_steps.discard(key)
            step_text.pop(key, None)
    return turns

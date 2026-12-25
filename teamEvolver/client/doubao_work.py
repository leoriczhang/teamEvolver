"""Doubao Work (LarkShell) local session capture.

Each session lives under
``~/Library/Application Support/LarkShell/aha/users/<hash>/doubao/.doubao/agent_mode/workspace/.sessions/<sid>/``:
``agents/m_*/system/trajectory.jsonl`` holds OpenAI-style messages (no timestamps or cwd) and
``assignment.md`` holds append-only requests with ISO8601 timestamps. Team Skills are synced
into ``<workspace>/.user_skills``.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .local import atomic_json, capture_global_policy, capture_policy, profile_key, read_json
from .transcripts import Turn, clean, obj, timestamp

SESSION_ID = re.compile(r"[A-Za-z0-9._-]{1,160}")
ASSIGNMENT_HEADER = re.compile(r"^##\s+\[([^\]]+)\]\s*需求\s*$", re.MULTILINE)
BOARD_UPDATED = re.compile(r"_最后更新：([^_\s]+)_")
MAX_TRAJECTORY = 64 * 1024 * 1024
MAX_SESSION_SCAN = 2000
MATCH_WINDOW = 24 * 60 * 60
_IDB_SESSION = re.compile(r'"(?:local_conversation_id|sessionId)"\s*:\s*"([A-Za-z0-9._-]{1,160})"')
_IDB_FOLDER = re.compile(r'"folder_path"\s*:\s*"([^"]{1,1024})"')
_LARK_CHAT = re.compile(r"(/[^\"\s\\]*lark-chats/[^\"\s\\]+)")


def workspaces():
    override = os.environ.get("DOUBAO_WORK_HOME")
    if override:
        path = Path(override).expanduser()
        return [path] if path.is_dir() and not path.is_symlink() else []
    base = Path.home() / "Library" / "Application Support" / "LarkShell" / "aha" / "users"
    roots = []
    try:
        users = sorted(base.iterdir())
    except OSError:
        return roots
    for user in users:
        if not user.is_dir() or user.is_symlink():
            continue
        workspace = user / "doubao" / ".doubao" / "agent_mode" / "workspace"
        if workspace.is_dir() and not workspace.is_symlink():
            roots.append(workspace)
    return roots


def default_skill_dir():
    roots = workspaces()
    return roots[0] / ".user_skills" if roots else None


def session_dirs(workspace):
    try:
        entries = [p for p in (Path(workspace) / ".sessions").iterdir()
                   if p.is_dir() and not p.is_symlink() and SESSION_ID.fullmatch(p.name)]
    except OSError:
        return []
    return sorted(entries, key=lambda path: _mtime(path), reverse=True)


def _mtime(path):
    try:
        return path.stat().st_mtime
    except OSError:
        return 0


def system_paths(session_dir):
    agents = Path(session_dir) / "agents"
    try:
        dirs = sorted(p for p in agents.iterdir() if p.is_dir() and not p.is_symlink() and p.name.startswith("m_"))
    except OSError:
        return None, None
    for agent in dirs:
        system = agent / "system"
        trajectory = system / "trajectory.jsonl"
        if trajectory.is_file() and not trajectory.is_symlink():
            return trajectory, system / "assignment.md"
    return None, None


def assignment_turns(path):
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    headers = list(ASSIGNMENT_HEADER.finditer(text))
    turns = []
    for index, match in enumerate(headers):
        end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
        started = timestamp(match.group(1))
        if not started:
            continue
        turns.append({"start": started, "prompt": text[match.end():end].strip()})
    return turns


def _board_updated(session_dir):
    try:
        text = (Path(session_dir) / "board.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    match = BOARD_UPDATED.search(text)
    return timestamp(match.group(1)) if match else 0


def _rows(path):
    try:
        with Path(path).open("rb") as stream:
            data = stream.read(MAX_TRAJECTORY)
    except OSError:
        return []
    rows = []
    for line in data.splitlines(keepends=True):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except (ValueError, UnicodeError):
            if not line.endswith(b"\n"):
                break
            continue
        if isinstance(value, dict):
            rows.append(value)
    return rows


def _content(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = []
        for block in value:
            if isinstance(block, dict) and isinstance(block.get("text"), str):
                parts.append(block["text"])
            elif isinstance(block, str):
                parts.append(block)
        return "\n".join(parts)
    if isinstance(value, dict) and isinstance(value.get("text"), str):
        return value["text"]
    return ""


def _fresh_segment():
    return {"prompts": [], "calls": {}, "results": {}, "response": "", "terminal": False}


def _segments(rows):
    segments, current = [], None
    for row in rows:
        role = str(row.get("role") or "").strip().lower()
        if role == "user":
            text = _content(row.get("content")).strip()
            if current is not None and (current["terminal"] or current["response"] or current["calls"]):
                if current["terminal"] or current["response"]:
                    segments.append(current)
                current = _fresh_segment()
            elif current is None:
                current = _fresh_segment()
            if text:
                current["prompts"].append(text)
            continue
        if current is None:
            current = _fresh_segment()
        if role == "assistant":
            calls = row.get("tool_calls")
            text = _content(row.get("content")).strip()
            has_calls = isinstance(calls, list) and bool(calls)
            if has_calls and current["terminal"]:
                segments.append(current)
                current = _fresh_segment()
            if has_calls:
                for call in calls:
                    call = obj(call)
                    ident = call.get("id")
                    function = obj(call.get("function"))
                    name = function.get("name")
                    arguments = function.get("arguments")
                    if isinstance(arguments, str):
                        try:
                            arguments = json.loads(arguments)
                        except ValueError:
                            pass
                    if isinstance(ident, str) and ident and isinstance(name, str) and name:
                        current["calls"][ident] = (name, arguments if arguments is not None else {})
                current["terminal"] = False
            if text:
                current["response"] = text
                current["terminal"] = not has_calls
        elif role == "tool":
            ident = row.get("tool_call_id")
            content = _content(row.get("content"))
            if isinstance(ident, str) and ident:
                error = bool(row.get("is_error") or row.get("error"))
                if not error:
                    match = re.search(r"exited with code (\d+)", content[:400])
                    if match and match.group(1) != "0":
                        error = True
                current["results"][ident] = (content, error)
    if current is not None and (current["response"] or current["calls"]):
        segments.append(current)
    return [segment for segment in segments if segment["response"]]


def _norm(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _prompt_key(text):
    return re.sub(r"\]\([^)]*\)", "](", _norm(text))


def _prompt_match(prompt, candidates):
    key = _prompt_key(prompt)
    if not key:
        return False
    for item in candidates:
        other = _prompt_key(item)
        if not other:
            continue
        if key == other or key[:200] == other[:200]:
            return True
        if len(key) >= 10 and len(other) >= 10 and (key in other or other in key):
            return True
    return False


def _pair(meta, segments):
    pairs = [None] * len(segments)
    used = set()
    for index, segment in enumerate(segments):
        for position, entry in enumerate(meta):
            if position in used:
                continue
            if _prompt_match(entry["prompt"], segment["prompts"]):
                pairs[index] = entry
                used.add(position)
                break
    remaining_meta = [entry for position, entry in enumerate(meta) if position not in used]
    remaining_segments = [index for index, entry in enumerate(pairs) if entry is None]
    for index, entry in zip(remaining_segments, remaining_meta):
        pairs[index] = entry
    return list(zip(pairs, segments))


def _idb_pairs(text):
    sessions = [(match.start(), match.group(1)) for match in _IDB_SESSION.finditer(text)]
    folders = [(match.start(), match.group(1)) for match in _IDB_FOLDER.finditer(text)
               if match.group(1).startswith("/")]
    for position, ident in sessions:
        best, gap = "", None
        for folder_position, folder in folders:
            distance = abs(folder_position - position)
            if distance <= 4000 and (gap is None or distance < gap):
                best, gap = folder, distance
        if best:
            yield ident, best


def _indexed_folders(workspace):
    try:
        user = Path(workspace).parents[3]
    except IndexError:
        return {}
    base = user / "profile_explorer" / "IndexedDB"
    try:
        folders = [p for p in base.iterdir() if p.is_dir() and not p.is_symlink() and "doubao" in p.name.lower()]
    except OSError:
        return {}
    mapping = {}
    for folder in folders[:4]:
        try:
            files = [p for p in folder.rglob("*") if p.is_file() and not p.is_symlink()][:64]
        except OSError:
            continue
        for path in files:
            try:
                if path.stat().st_size > 16 * 1024 * 1024:
                    continue
                data = path.read_bytes()
            except OSError:
                continue
            for encoding in ("utf-8", "utf-16-le"):
                text = data.decode(encoding, errors="ignore")
                for ident, cwd in _idb_pairs(text):
                    mapping.setdefault(ident, cwd)
    return mapping


def _chats_match(started):
    if not started:
        return ""
    base = Path.home() / ".doubao" / "lark-chats"
    try:
        candidates = [p for p in base.glob("*/*") if p.is_dir() and not p.is_symlink()]
    except OSError:
        return ""
    best, gap = "", None
    for path in candidates:
        modified = _mtime(path)
        distance = abs(modified - started)
        if distance <= 30 * 60 and (gap is None or distance < gap):
            best, gap = str(path), distance
    return best


def _infer_cwd(rows):
    counts = {}
    for row in rows:
        blob = json.dumps(row, ensure_ascii=False)
        for match in _LARK_CHAT.finditer(blob):
            path = Path(match.group(1).rstrip(".,;:)'"))
            for candidate in (path, *path.parents):
                if "lark-chats" not in str(candidate):
                    break
                if candidate.is_dir():
                    counts[str(candidate)] = counts.get(str(candidate), 0) + 1
                    break
    return max(counts, key=counts.get) if counts else ""


def resolve_cwd(session_dir, workspace=None, rows=None, meta=None):
    session_dir = Path(session_dir)
    workspace = Path(workspace) if workspace else session_dir.parent.parent
    mapping = _indexed_folders(workspace)
    if cwd := mapping.get(session_dir.name):
        return cwd
    started = meta[0]["start"] if meta else _mtime(session_dir)
    if cwd := _chats_match(started):
        return cwd
    if rows is None:
        trajectory, _ = system_paths(session_dir)
        rows = _rows(trajectory) if trajectory else []
    return _infer_cwd(rows)


def load_session(session_dir, workspace=None):
    session_dir = Path(session_dir)
    workspace = Path(workspace) if workspace else session_dir.parent.parent
    trajectory, assignment = system_paths(session_dir)
    if not trajectory:
        return None
    rows = _rows(trajectory)
    segments = _segments(rows)
    meta = assignment_turns(assignment) if assignment else []
    cwd = resolve_cwd(session_dir, workspace, rows, meta)
    modified = _mtime(trajectory)
    board = _board_updated(session_dir)
    pairs = _pair(meta, segments)
    turns = []
    for index, (entry, segment) in enumerate(pairs, 1):
        prompt = entry["prompt"] if entry else "\n".join(segment["prompts"]).strip()
        if not prompt:
            continue
        started = entry["start"] if entry else modified
        if not started:
            continue
        completed = started
        if index < len(pairs):
            following = pairs[index][0]
            if following and following["start"] > started:
                completed = following["start"]
        else:
            completed = max(started, board)
        turns.append({
            "key": f"{session_dir.name}:{index}",
            "prompt": prompt,
            "response": segment["response"],
            "start": started,
            "completed": completed,
            "calls": segment["calls"],
            "results": segment["results"],
            "cwd": cwd,
        })
    return {"sid": session_dir.name, "cwd": cwd, "turns": turns, "trajectory": str(trajectory)}


def parse(path, ident):
    trajectory = Path(path)
    session_dir = trajectory.parents[3] if len(trajectory.parents) > 3 else trajectory.parent
    data = load_session(session_dir)
    if not data:
        return []
    turns = []
    for item in data["turns"]:
        if not item["response"]:
            continue
        turn = Turn(key=item["key"], start=item["start"], cwd=item["cwd"], prompts=[item["prompt"]],
                    response=item["response"], completed=item["completed"])
        for call_id, (name, arguments) in item["calls"].items():
            turn.call(call_id, name, arguments)
        for call_id, (content, error) in item["results"].items():
            turn.result(call_id, content, error)
        turns.append(turn)
    return turns


def _candidates(session_id, project=None):
    result = []
    for workspace in workspaces():
        dirs = session_dirs(workspace)
        if isinstance(session_id, str) and session_id:
            direct = next((path for path in dirs if path.name == session_id), None)
            if direct:
                return [(direct, workspace)]
        result.extend((path, workspace) for path in dirs[:120])
    return result


def _match_rows(rows, turns):
    matched, used, pending = {}, set(), []
    for position, row in enumerate(rows):
        if not isinstance(row, dict) or row.get("tool_calls"):
            continue
        found = [index for index, item in enumerate(turns)
                 if index not in used and _prompt_match(row.get("prompt_text"), [item["prompt"]])]
        if len(found) == 1:
            matched[position] = found[0]
            used.add(found[0])
        else:
            pending.append(position)
    remaining = [index for index in range(len(turns)) if index not in used]
    if pending and len(pending) == len(remaining):
        for position, index in zip(pending, remaining):
            matched[position] = index
    elif pending:
        for position in pending:
            at = timestamp(rows[position].get("timestamp")) if rows[position].get("timestamp") else 0
            best, gap = None, None
            for index in remaining:
                if index in used:
                    continue
                created = float(turns[index]["start"] or 0)
                distance = abs(created - at) if at and created else 0
                if best is None or distance < gap:
                    best, gap = index, distance
            if best is not None and (not at or gap <= MATCH_WINDOW):
                matched[position] = best
                used.add(best)
    return matched


def _convert(item, mode):
    calls, results = [], []
    for call_id, (name, arguments) in item["calls"].items():
        if not isinstance(call_id, str) or not call_id or not isinstance(name, str) or not name:
            continue
        raw = arguments if isinstance(arguments, str) else json.dumps(arguments, ensure_ascii=False, default=str)
        calls.append({"id": call_id, "type": "function", "function": {"name": name, "arguments": clean(raw, mode)}})
        result = item["results"].get(call_id)
        if result is None:
            continue
        content, error = result
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, default=str)
        results.append({"tool_call_id": call_id, "tool_name": name,
                        "content": clean(text, mode), "has_error": bool(error)})
    return calls, results


def merge_report_turns(profile, session_id, rows, *, project=None, tool_content="text"):
    """Fill tool calls/results missing from a Skill report using the local trajectory."""
    if not rows:
        return 0
    best, best_matches = None, {}
    for session_dir, workspace in _candidates(session_id, project):
        data = load_session(session_dir, workspace)
        if not data or not data["turns"]:
            continue
        matches = _match_rows(rows, data["turns"])
        if len(matches) > len(best_matches):
            best, best_matches = data, matches
        if len(best_matches) >= len(rows):
            break
    if not best:
        return 0
    enriched = 0
    for position, index in best_matches.items():
        item = best["turns"][index]
        if not item["calls"]:
            continue
        rows[position]["tool_calls"], rows[position]["tool_results"] = _convert(item, tool_content)
        enriched += 1
    return enriched


def discover(profile, now):
    """Watch the default LarkShell workspaces (or an explicit transcript root)."""
    from .capture import enqueue, project_rule

    cfg = read_json(profile_key(profile) / "config.json", {})
    configured = (cfg.get("transcript_roots") or {}).get("doubao-work")
    rules = capture_policy(profile, runtime="doubao-work")
    cutoffs = list(rules.values())
    global_since = capture_global_policy(profile).get("doubao-work")
    if global_since is not None:
        cutoffs.append(global_since)
    if not cutoffs:
        return {}
    candidates = [Path(configured).expanduser()] if configured else workspaces()
    roots = [Path(root).expanduser().resolve() for root in candidates if Path(root).expanduser().is_dir()]
    if not roots:
        return {}
    state_path = profile_key(profile) / "doubao-work-watch.json"
    prior = read_json(state_path, {})
    touched, scanned = {}, 0
    since = max(min(cutoffs), cfg.get("harness_watch_since", 0), now - MATCH_WINDOW)
    for root in roots:
        for session_dir in session_dirs(root):
            scanned += 1
            if scanned > MAX_SESSION_SCAN:
                break
            trajectory, _ = system_paths(session_dir)
            if not trajectory:
                continue
            try:
                observed = trajectory.stat()
            except OSError:
                continue
            if observed.st_mtime < since or not observed.st_size:
                continue
            key = str(trajectory)
            signature = [observed.st_mtime_ns, observed.st_size]
            if prior.get(key) == signature:
                touched[key] = signature
                continue
            cwd = resolve_cwd(session_dir, root)
            rule = project_rule(profile, cwd, runtime="doubao-work") if cwd else None
            if not rule or observed.st_mtime < rule[1]:
                touched[key] = signature
                continue
            if enqueue(profile, "doubao-work", {"session_id": session_dir.name, "hook_event_name": "Stop",
                                                "cwd": cwd, "transcript_path": key}):
                touched[key] = signature
    if touched != prior:
        atomic_json(state_path, touched)
    return {"doubao_work_scan_limited": 1} if scanned > MAX_SESSION_SCAN else {}

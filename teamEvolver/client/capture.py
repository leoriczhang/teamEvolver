"""Hook inbox (no network) and an explicitly started background capture worker."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from . import bundles, receipts, transcripts
from .http import ApiError
from .local import (
    ClientError,
    atomic_json,
    capture_global_policy,
    capture_policy,
    config,
    fingerprint,
    home,
    profile_key,
    read_json,
)
from .local import (
    automatic_project_rule as project_rule,
)

QUIET_SECONDS = 5 * 60
MAX_WAIT_SECONDS = 72 * 60 * 60
MAX_PENDING = 500
SESSION_ID = re.compile(r"[A-Za-z0-9._-]{1,160}")
SNAPSHOT_RUNTIMES = {"opencode", "pi-agent", "hermes-agent"}
FILE_HOOK_RUNTIMES = {"codex", "claude-code", "cursor", "qoder", "kimi-code", "zcode"}
MANAGED_HOOK_RUNTIMES = {"cursor", "qoder", "kimi-code", "zcode"}
GENERATION_RUNTIMES = {"cursor", "zcode"}


@contextmanager
def exclusive(path, *, wait=False):
    """Per-profile OS lock: releases on crash and serializes workers/writers."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(fd, "r+b") as stream:
        if os.name == "nt":
            import msvcrt

            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise ClientError("Another TE client process owns this operation") from exc
        else:
            import fcntl

            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ClientError("Another TE client process owns this operation") from exc
        yield


def runtime_root(runtime):
    if runtime == "codex":
        return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser() / "sessions"
    if runtime == "claude-code":
        return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser() / "projects"
    if runtime == "qoder":
        from .native_hooks import qoder_home

        return qoder_home() / "projects"
    if runtime == "kimi-code":
        from .native_hooks import kimi_home

        return kimi_home() / "sessions"
    if runtime == "deepseek-harness":
        return Path(os.environ.get("DSH_HOME") or Path.home() / ".dsh").expanduser() / "sessions"
    if runtime == "workbuddy":
        return runtime_roots("workbuddy")[0]
    if runtime == "doubao-work":
        from . import doubao_work

        roots = doubao_work.workspaces()
        return roots[0] if roots else None
    return None


def runtime_roots(runtime):
    if runtime == "doubao-work":
        from . import doubao_work

        return doubao_work.workspaces()
    if runtime == "workbuddy":
        roots = []
        for base in (os.environ.get("WORKBUDDY_HOME"), os.environ.get("CODEBUDDY_HOME")):
            if base:
                roots.append(Path(base).expanduser() / "projects")
        roots.extend(Path.home() / name / "projects" for name in (".workbuddy", ".workbuddy-ai", ".codebuddy"))
        return roots
    root = runtime_root(runtime)
    return [root] if root else []


def allowed_source(path, runtime, cfg, profile=None, *, generation_event=False):
    if not isinstance(path, str) or not path:
        return None
    path = Path(path).expanduser()
    if not path.is_absolute():
        return None
    path = path.resolve()
    if path.exists():
        if not path.is_file() or path.stat().st_nlink != 1:
            return None
    if runtime in SNAPSHOT_RUNTIMES:
        root = (profile_key(profile) / "capture-snapshots").resolve() if profile else None
        return path if root and path.parent == root and path.suffix == ".jsonl" else None
    if generation_event:
        root = (profile_key(profile) / f"{runtime}-generations").resolve()
        return path if runtime in GENERATION_RUNTIMES and path.parent == root and path.suffix == ".json" else None
    configured = (cfg.get("transcript_roots") or {}).get(runtime)
    roots = [configured] if configured else runtime_roots(runtime)
    resolved = [Path(root).expanduser().resolve() for root in roots if root]
    if resolved and path.suffix == ".jsonl" and any(path.is_relative_to(root) for root in resolved):
        return path
    return None


def enqueue(profile, runtime, event):
    """Record only a path and scope; never read a transcript from the Hook."""
    with exclusive(profile_key(profile) / "inbox.lock", wait=True):
        return _enqueue(profile, runtime, event)


def _enqueue(profile, runtime, event):
    cfg = config(profile)
    if runtime not in {*transcripts.RUNTIMES, *GENERATION_RUNTIMES} or not isinstance(event, dict):
        return False
    if runtime == "cursor":
        return _cursor_event(profile, cfg, event)
    if runtime in SNAPSHOT_RUNTIMES:
        return False  # Plugins write their own scoped, validated snapshots.
    if runtime in MANAGED_HOOK_RUNTIMES and not _runtime_auto(cfg, runtime):
        return False
    event_type = event.get("hook_event_name")
    ident = event.get("session_id")
    if not isinstance(ident, str) or not SESSION_ID.fullmatch(ident):
        return False
    rule = project_rule(profile, event.get("cwd"), runtime=runtime)
    if runtime == "zcode":
        return not event.get("agent_id") and _zcode_event(profile, cfg, event, ident, rule)
    if (event_type not in {"Stop", "SessionEnd"} or event.get("agent_id")
            or event.get("stop_hook_active") or (event_type == "Stop" and event.get("background_tasks"))):
        return False
    if runtime == "kimi-code":
        return _kimi_event(profile, cfg, event, ident, rule)
    if not rule or not (source := allowed_source(event.get("transcript_path"), runtime, cfg, profile)):
        return False
    return _queue(profile, cfg, runtime, source, ident, rule, terminal=event_type == "SessionEnd")


def _kimi_event(profile, cfg, event, ident, rule):
    from .kimi_session import wire_path

    turn = event.get("turn_id")
    reply = event.get("response_text")
    if (not rule or event.get("hook_event_name") != "Stop" or type(turn) is not int or turn < 0
            or event.get("finish_reason") != "completed" or not isinstance(reply, str) or not reply.strip()
            or event.get("client_type") != "kimi_code_cli"):
        return False
    root = (cfg.get("transcript_roots") or {}).get("kimi-code") or runtime_root("kimi-code")
    source = allowed_source(event.get("transcript_path"), "kimi-code", cfg, profile)
    if not source or wire_path(source, ident, Path(root).resolve()) is None:
        return False
    return _queue(profile, cfg, "kimi-code", source, ident, rule, terminal=True, turn_key=str(turn),
                  answer_digest=fingerprint(reply.strip()))


def _zcode_event(profile, cfg, event, ident, rule):
    from . import hook_generations, zcode_session

    turn, cwd = event.get("turnId"), event.get("cwd")
    if type(turn) is int and turn >= 0:
        turn = str(turn)
    at = transcripts.timestamp(event.get("timestamp"))
    if (not rule or not isinstance(turn, str) or not SESSION_ID.fullmatch(turn)
            or at < rule[1] or not (payload := zcode_session.event_payload(event))):
        return False
    marker = _marker(cfg, "zcode", ident, rule, turn)
    if (profile_key(profile) / "capture-cursors" / f"{marker}.json").exists():
        return False
    return hook_generations.record(profile, cfg, rule, ident, turn, payload, queue=_queue, marker=marker,
                                   authorized_cwd=str(Path(cwd).resolve()), runtime="zcode", now=at)


def _marker(cfg, runtime, ident, rule, turn_key=None):
    root, since = rule
    parts = (runtime, root, ident, since, cfg["url"], cfg["tenant"], cfg["user_id"])
    return fingerprint(*parts, turn_key) if turn_key else fingerprint(*parts)


def _cursor_event(profile, cfg, event):
    from . import hook_generations

    roots = event.get("workspace_roots")
    ident, generation = event.get("conversation_id"), event.get("generation_id")
    if (not _runtime_auto(cfg, "cursor") or not isinstance(roots, list) or len(roots) != 1
            or not all(isinstance(value, str) and SESSION_ID.fullmatch(value) for value in (ident, generation))):
        return False
    cwd = roots[0]
    rule = project_rule(profile, cwd, runtime="cursor")
    actual = event.get("cwd")
    if not rule or (actual is not None and project_rule(profile, actual, runtime="cursor") != rule):
        return False
    marker = _marker(cfg, "cursor", ident, rule, generation)
    if (profile_key(profile) / "capture-cursors" / f"{marker}.json").exists():
        return False
    return hook_generations.record(profile, cfg, rule, ident, generation, event, queue=_queue,
                                   marker=marker, authorized_cwd=str(Path(cwd).resolve()))


def _queue(profile, cfg, runtime, source, ident, rule, *, terminal=False, turn_key=None, answer_digest=None):
    root, since = rule
    queue = profile_key(profile) / "capture-inbox"
    marker = _marker(cfg, runtime, ident, rule, turn_key)
    # Separate Stop and SessionEnd receipts so a racing Stop cannot postpone a closed Session.
    path = queue / f"{marker}.{'end' if terminal else 'stop'}.json"
    if not path.exists() and queue.is_dir() and sum(1 for _ in queue.glob("*.json")) >= MAX_PENDING:
        return False
    atomic_json(path, {"runtime": runtime, "path": str(source), "id": ident, "root": root,
                       "since": since, "recorded_at": time.time(), "terminal": terminal, "key": marker,
                       "turn_key": turn_key, "answer_digest": answer_digest})
    if runtime in {"codex", "claude-code"}:
        tracked = profile_key(profile) / "capture-sources" / f"{marker}.json"
        if not tracked.exists():
            atomic_json(tracked, {"runtime": runtime, "path": str(source), "id": ident, "root": root, "since": since})
    return True


def _runtime_auto(cfg, runtime):
    enabled = cfg.get("runtimes") or [cfg.get("runtime")]
    capture_mode = ((cfg.get("features") or {}).get("capture") or {}).get("mode")
    return runtime in enabled and capture_mode == "auto"


def adapter_authorized(profile, runtime, cwd):
    return (runtime in SNAPSHOT_RUNTIMES and _runtime_auto(config(profile), runtime)
            and project_rule(profile, cwd, runtime=runtime) is not None)


def snapshot(profile, runtime, doc):
    """Save only a completed active branch after rechecking the profile and its project scope."""
    cfg = config(profile)
    ident, cwd, rows = doc.get("id"), doc.get("cwd"), doc.get("rows")
    if not isinstance(ident, str) or not SESSION_ID.fullmatch(ident) or not isinstance(rows, list):
        return False
    from . import native_sessions

    with exclusive(profile_key(profile) / "inbox.lock", wait=True):
        if not adapter_authorized(profile, runtime, cwd):
            return False
        rule = project_rule(profile, cwd, runtime=runtime)
        if not rule or config(profile) != cfg:
            return False
        data = "\n".join(json.dumps(row, ensure_ascii=False, allow_nan=False) for row in rows).encode() + b"\n"
        if len(data) > transcripts.MAX_PAYLOAD:
            return False
        turns = transcripts.project_turns(native_sessions.parse("", rows, runtime, ident), *rule)
        if not turns:
            return False
        # Content-addressed snapshots preserve the exact bytes a worker is currently processing.
        base = profile_key(profile) / "capture-snapshots"
        source = base / (hashlib.sha256(data).hexdigest() + ".jsonl")
        queue = profile_key(profile) / "capture-inbox"
        root, since = rule
        marker = fingerprint(runtime, root, ident, since, cfg["url"], cfg["tenant"], cfg["user_id"])
        item = queue / f"{marker}.stop.json"
        # Check the queue cap before writing any native messages.
        if not item.exists() and sum(1 for _ in queue.glob("*.json")) >= MAX_PENDING:
            return False
        base.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not source.exists():
            fd, tmp = tempfile.mkstemp(prefix=".te-", dir=base)
            try:
                with os.fdopen(fd, "wb") as output:
                    output.write(data)
                os.replace(tmp, source)
            finally:
                Path(tmp).unlink(missing_ok=True)
        return _queue(profile, cfg, runtime, source, ident, rule)


def _process(profile, item, api, *, quiet, now):
    cfg = config(profile)
    root, since, runtime = item["root"], item["since"], item["runtime"]
    turn_key = item.get("turn_key")
    generation_event = runtime in GENERATION_RUNTIMES and bool(turn_key)
    expected = _marker(cfg, runtime, item["id"], (root, since), turn_key)
    if (expected != item["key"] or project_rule(profile, root, runtime=runtime) != (root, since)
            or not (source := allowed_source(item["path"], runtime, cfg, profile, generation_event=generation_event))):
        return "disabled"
    if runtime in SNAPSHOT_RUNTIMES and not adapter_authorized(profile, runtime, root):
        return "disabled"
    if runtime in MANAGED_HOOK_RUNTIMES and not _runtime_auto(cfg, runtime):
        return "disabled"
    if (profile_key(profile) / "repair-pending" / f"{item['key']}.json").is_file():
        return "repair_wait"
    if not item["terminal"]:
        try:
            modified = source.stat().st_mtime
        except FileNotFoundError:
            modified = item["recorded_at"]
        if now - max(modified, item["recorded_at"]) < quiet:
            return "waiting"
    elif now < item["recorded_at"] + 2:
        return "waiting"
    if generation_event:
        from .hook_generations import parse

        if not _runtime_auto(cfg, runtime):
            return "disabled"
        parsed = parse(source, item["id"], turn_key)
    else:
        parsed = transcripts.parse(source, runtime, item["id"])
    if runtime == "kimi-code" and turn_key is not None:
        parsed = [turn for turn in parsed if turn.key == turn_key
                  and fingerprint(turn.response.strip()) == item.get("answer_digest")]
    paths = {}

    def owns(path):
        if path not in paths:
            paths[path] = project_rule(profile, path, runtime=runtime) == (root, since)
        return paths[path]

    turns = [t for t in transcripts.project_turns(parsed, root, since) if all(owns(p) for p in {t.cwd, *t.paths})]
    cursor_path = profile_key(profile) / "capture-cursors" / f"{item['key']}.json"
    cursor = read_json(cursor_path, {})
    if cursor:
        try:
            turns = turns[next(i for i, t in enumerate(turns) if t.key == cursor["turn"]) + 1:]
        except StopIteration:
            # Never replay history if a transcript was compacted, replaced, or forked underneath us.
            return "source_changed"
    if not turns:
        return "waiting" if not cursor and now - item["recorded_at"] < 90 else "empty"
    pending_path = profile_key(profile) / "capture-pending" / f"{item['key']}.json"
    pending = read_json(pending_path)
    last = turns[-1].key
    newest = last
    if not pending:
        # A reviewed historical preview may already have filled part of this waiting hook batch.
        folder = receipts.receipt_directory(profile, cfg, fingerprint(runtime, item["id"]))
        manual = set()
        for path in folder.glob("*.json"):
            saved = read_json(path)
            if saved.get("preview") and saved.get("ingestion_id"):
                manual.update(saved["turns"])
        if manual:
            missing = [receipts.signature(transcripts.adapt_turn(t, 1, "omit", lambda *args: None)) not in manual
                       for t in turns]
            if not any(missing):
                return "empty"
            begin = missing.index(True)
            end = missing.index(False, begin) if False in missing[begin:] else len(turns)
            turns = turns[begin:end]
            last = turns[-1].key
    if pending:
        # A timeout may have accepted this exact batch. Don't fold in additional turns on retries.
        matching = [i for i, turn in enumerate(turns) if turn.key == pending["last"]]
        first = next((i for i, t in enumerate(turns) if t.key == pending["first"]), None)
        if not matching or first is None or first > matching[0] or (first and not pending.get("range_version")):
            return "source_changed"
        turns, last = turns[first:matching[0] + 1], pending["last"]
    paths.clear()
    if project_rule(profile, root, runtime=runtime) != (root, since) or not all(
            owns(p) for turn in turns for p in {turn.cwd, *turn.paths}):
        return "disabled"
    payload = transcripts.envelope(item["runtime"], item["id"], cfg["user_id"], turns,
                                   known=bundles.skill_observer(profile), tool_content=cfg.get("tool_content", "text"),
                                   legacy=bool(pending and not pending.get("range_version")),
                                   injected=bundles.injected_skills(profile, runtime=item["runtime"]))
    if project_rule(profile, root, runtime=runtime) != (root, since):
        return "disabled"
    payload_hash = fingerprint(json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")))
    if pending and pending.get("payload_hash") != payload_hash:
        return "source_changed"
    if not pending:
        atomic_json(pending_path, {"first": turns[0].key, "last": last, "payload_hash": payload_hash,
                                   "range_version": 2})
    _, _, result = api.request("POST", "/ingest_session", body=payload)
    if not isinstance(result, dict) or not result.get("ingestion_id"):
        raise ClientError("TE did not return a Session receipt")
    receipts.journal(profile, cfg, payload, receipt=result, pre_scope=sum(
        t.start < since for t in transcripts.project_turns(parsed, root, 0)))
    atomic_json(cursor_path, {"turn": last, "external_id": payload["session_id"],
                              "ingestion_id": result["ingestion_id"], "accepted_at": now, "runtime": item["runtime"]})
    pending_path.unlink(missing_ok=True)
    return "more" if last != newest else "sent"


def _superseded(path, item):
    if item["terminal"]:
        stop = read_json(path.with_name(path.name.replace(".end.", ".stop.")), {})
        return stop.get("recorded_at", 0) > item["recorded_at"]
    end = read_json(path.with_name(path.name.replace(".stop.", ".end.")), {})
    return end.get("recorded_at", 0) >= item["recorded_at"]


def drain(profile, api, *, quiet=QUIET_SECONDS, now=None):
    from .reporting import retry_reports

    now = time.time() if now is None else now
    base = profile_key(profile)
    counts = retry_reports(profile, api)
    with exclusive(base / "capture.lock"):
        try:
            from . import trae_harness

            for state, count in trae_harness.scan(profile, now).items():
                counts[state] = count
        except (OSError, ValueError):
            pass
        for state, count in discover_harness(profile, now).items():
            counts[state] = count
        for state, count in discover_workbuddy(profile, now).items():
            counts[state] = count
        try:
            from . import doubao_work

            for state, count in doubao_work.discover(profile, now).items():
                counts[state] = count
        except (OSError, ValueError):
            pass
        files = sorted((base / "capture-inbox").glob("*.json"))
        for path in files:
            item = None
            try:
                with exclusive(base / "inbox.lock"):
                    original = path.stat()
                    item = read_json(path)
                if not item:
                    continue
                if _superseded(path, item):
                    state = "superseded"
                else:
                    state = _process(profile, item, api, quiet=quiet, now=now)
            except FileNotFoundError:
                continue
            except ApiError as exc:
                counts[exc.code] = counts.get(exc.code, 0) + 1
                if exc.status in {400, 409, 413, 422}:
                    state = "rejected"
                else:
                    # Network, credentials and server outages should leave the inbox retryable.
                    break
            except (ClientError, OSError, TypeError, KeyError):
                state = "unsupported"
            counts[state] = counts.get(state, 0) + 1
            if state in {"source_changed", "rejected", "expired", "unsupported"} and isinstance(item, dict):
                atomic_json(base / "capture-issues" / path.name, {
                    "runtime": item.get("runtime"), "session_id": item.get("id"),
                    "state": state, "observed_at": now,
                })
            if state not in {"waiting", "more", "repair_wait"}:
                try:
                    with exclusive(base / "inbox.lock"):
                        if path.stat().st_ino == original.st_ino:
                            path.unlink()
                            if item.get("runtime") in GENERATION_RUNTIMES and item.get("turn_key"):
                                spool = base / f"{item['runtime']}-generations"
                                (spool / f"{item['key']}.json").unlink(missing_ok=True)
                except (FileNotFoundError, ClientError):
                    pass
        with exclusive(base / "inbox.lock", wait=True):
            referenced = set()
            for path in (base / "capture-inbox").glob("*.json"):
                try:
                    referenced.add(str(read_json(path, {}).get("path")))
                except (ClientError, AttributeError):
                    continue
            for path in (base / "capture-snapshots").glob("*.jsonl"):
                if str(path) not in referenced:
                    path.unlink(missing_ok=True)
    return counts


def hook_stdin(profile, runtime):
    try:
        raw = sys.stdin.buffer.read(1024 * 1024 + 1)
        if len(raw) <= 1024 * 1024:
            enqueue(profile, runtime, json.loads(raw))
    except (ValueError, OSError):
        # Hooks must never block development or disclose a transcript on failure.
        return


def snapshot_stdin(profile, runtime):
    raw = sys.stdin.buffer.read(transcripts.MAX_PAYLOAD + 1)
    if len(raw) <= transcripts.MAX_PAYLOAD and isinstance(doc := json.loads(raw), dict):
        return snapshot(profile, runtime, doc)
    return False


def hermes_export(profile, executable, ident, cwd):
    runtime = "hermes-agent"
    if not SESSION_ID.fullmatch(ident) or not adapter_authorized(profile, runtime, cwd):
        return False
    if not Path(executable).is_absolute() or not Path(executable).is_file():
        return False
    with tempfile.TemporaryDirectory(prefix="te-hermes-") as folder:
        export = Path(folder) / "session.jsonl"
        proc = subprocess.run([executable, "sessions", "export", str(export), "--format", "jsonl",
                               "--session-id", ident], cwd=cwd, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=25)
        if proc.returncode or not export.is_file() or export.stat().st_size > transcripts.MAX_SOURCE:
            return False
        records = transcripts.source_records(export)
    if len(records) != 1:
        return False
    from .native_sessions import hermes_projection

    return snapshot(profile, runtime, {"id": ident, "cwd": cwd, "rows": [
        {"type": "te_hermes_session", "id": ident, "cwd": cwd}, hermes_projection(records[0])]})


def opencode_export(profile, executable, ident, cwd, observed):
    from .native_sessions import opencode_export as project

    runtime = "opencode"
    since = transcripts.timestamp(float(observed))
    if not since or not SESSION_ID.fullmatch(ident) or not adapter_authorized(profile, runtime, cwd):
        return False
    if not Path(executable).is_absolute() or not Path(executable).is_file():
        return False
    # The hook precedes the final database commit, so wait briefly and retry a stale projection.
    time.sleep(0.6)
    for _ in range(3):
        if not adapter_authorized(profile, runtime, cwd):
            return False
        with tempfile.TemporaryFile() as output:
            proc = subprocess.run([executable, "--standalone", "session", "export", ident], cwd=cwd,
                                  stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL, timeout=20)
            if proc.returncode or output.tell() > transcripts.MAX_SOURCE:
                return False
            output.seek(0)
            rows = project(transcripts.obj(json.load(output)), ident, cwd, since)
        if rows:
            return snapshot(profile, runtime, {"id": ident, "cwd": cwd, "rows": rows})
        time.sleep(0.6)
    return False


def hook_config(runtime, *, profile, scope=None):
    if runtime not in FILE_HOOK_RUNTIMES | SNAPSHOT_RUNTIMES:
        raise ClientError(
            "No automatic hook installer for this runtime; use manual Session reporting "
            "or the documented export adapter")
    from . import native_hooks

    source = Path(scope).expanduser() if scope else native_hooks.default_path(runtime)
    if os.name == "nt":
        raise ClientError("Automatic hook installation requires macOS/Linux; use the documented adapter command")
    command = shlex.join(["env", f"TEAMEVOLVER_CLIENT_HOME={home()}",
                          *client_argv(profile, "capture", "hook", "--runtime", runtime)])
    return source, command


def client_argv(profile, *args):
    """Resolve the running client for launch by a hook or a detached process."""
    from .update_state import seed

    entry = Path(sys.argv[0]).resolve()
    if entry.suffix == ".pyz":
        argv = [sys.executable, str(seed() if seed().is_file() else entry)]
    elif entry.name == "__main__.py":
        argv = [sys.executable, "-m", "teamEvolver.client"]
    else:
        argv = [str(entry)]
    return [*argv, "--profile", profile, *args]


def install_hooks(runtime, profile, *, scope=None, remove=False):
    path, command = hook_config(runtime, profile=profile, scope=scope)
    # Different profiles can update the same runtime settings file.
    with exclusive(home() / "hook-install.lock", wait=True):
        return _install_hooks(runtime, profile, path, command, remove=remove)


def _install_hooks(runtime, profile, path, command, *, remove):
    if runtime in SNAPSHOT_RUNTIMES | {"cursor", "kimi-code", "zcode"}:
        from . import native_hooks

        return native_hooks.install(runtime, profile, path, command, client_argv, remove=remove)
    doc = read_json(path, {})
    if not isinstance(doc, dict) or not isinstance(doc.get("hooks", {}), dict):
        raise ClientError("Existing Agent hook configuration is not a JSON object")
    hooks = doc.setdefault("hooks", {})
    events = ("Stop", "SessionEnd") if runtime in {"claude-code", "qoder"} or remove else ("Stop",)
    for event in events:
        groups = hooks.get(event, [])
        if not isinstance(groups, list):
            raise ClientError(f"Existing {event} hooks are not a list")
        if remove:
            for g in groups[:]:
                if isinstance(g, dict) and isinstance(g.get("hooks"), list):
                    prior = g["hooks"]
                    g["hooks"] = [h for h in prior if not isinstance(h, dict) or h.get("command") != command]
                    if prior != g["hooks"] and not g["hooks"]:
                        groups.remove(g)
            if not groups:
                hooks.pop(event, None)
        elif not any(isinstance(g, dict) and isinstance(g.get("hooks"), list)
                     and any(isinstance(h, dict) and h.get("command") == command for h in g["hooks"])
                     for g in groups):
            hooks[event] = [*groups, {"hooks": [{"type": "command", "command": command}]}]
    if path.exists() or not remove:
        atomic_json(path.resolve(), doc)
    result = {"runtime": runtime, "path": str(path), "action": "removed" if remove else "installed"}
    if runtime == "codex" and not remove:
        result["next_step"] = "Open Codex interactively, review and trust the TE Stop hook in /hooks."
    return result


HARNESS_ARTIFACT = re.compile(r"session(?:\.v\d+)?\.jsonl")


def discover_harness(profile, now):
    """Watch a configured plain JSONL root, or the default DSH plain store when present."""
    cfg = config(profile)
    watch_root = (cfg.get("transcript_roots") or {}).get("deepseek-harness")
    rules = capture_policy(profile, runtime="deepseek-harness")
    cutoffs = list(rules.values())
    global_since = capture_global_policy(profile).get("deepseek-harness")
    if global_since is not None:
        cutoffs.append(global_since)
    if not cutoffs:
        return {}
    if not watch_root:
        watch_root = runtime_root("deepseek-harness")
        if watch_root is None or not watch_root.is_dir():
            return {}
    watch_root = Path(watch_root).resolve()
    state_path = profile_key(profile) / "harness-watch.json"
    prior = read_json(state_path, {})
    touched, visited, skipped = {}, 0, 0
    since = max(min(cutoffs), cfg.get("harness_watch_since", 0), now - MAX_WAIT_SECONDS)
    from itertools import islice

    try:
        workspaces = list(islice(watch_root.iterdir(), 1000))
    except OSError:
        return {"harness_root_unavailable": 1}
    for workspace in workspaces:
        if not workspace.is_dir() or workspace.is_symlink():
            continue
        try:
            folders = list(islice(workspace.iterdir(), 2001))
        except OSError:
            continue
        for folder in folders:
            if not folder.is_dir() or folder.is_symlink() or not SESSION_ID.fullmatch(folder.name):
                continue
            visited += 1
            if visited > 2000:
                break
            try:
                versions = [p for p in islice(folder.iterdir(), 128) if HARNESS_ARTIFACT.fullmatch(p.name)
                            and not p.is_symlink() and p.is_file()]
                if not versions:
                    continue
                newest = max(versions, key=lambda p: int(p.name.split(".v")[1].split(".")[0]) if ".v" in p.name else 0)
                observed = newest.stat()
                if observed.st_mtime < since or not observed.st_size:
                    continue
                key = str(newest)
                signature = [observed.st_mtime_ns, observed.st_size]
                if prior.get(key) == signature:
                    touched[key] = signature
                    continue
                with newest.open("rb") as stream:
                    raw = stream.readline(64 * 1024)
                if not raw.endswith(b"\n"):
                    continue
                header = transcripts.harness_header(json.loads(raw))
                if not isinstance(header, dict) or header.get("id") != folder.name:
                    continue
                rule = project_rule(profile, header.get("cwd"), runtime="deepseek-harness")
                if (not rule or header.get("origin") == "subagent" or
                        transcripts.timestamp(header.get("createdAt")) < max(since, rule[1])):
                    touched[key] = signature
                    continue
                if enqueue(profile, "deepseek-harness", {"session_id": folder.name, "hook_event_name": "Stop",
                                                         "cwd": header["cwd"], "transcript_path": key}):
                    touched[key] = signature
            except (OSError, ValueError, AttributeError, TypeError):
                skipped += 1
        if visited > 2000:
            break
    if touched != prior:
        atomic_json(state_path, touched)
    return {"harness_scan_limited": 1} if visited > 2000 else {"harness_headers_skipped": skipped} if skipped else {}


def discover_workbuddy(profile, now):
    """Watch the default WorkBuddy/CodeBuddy JSONL roots (or an explicit transcript root)."""
    cfg = config(profile)
    configured = (cfg.get("transcript_roots") or {}).get("workbuddy")
    rules = capture_policy(profile, runtime="workbuddy")
    cutoffs = list(rules.values())
    global_since = capture_global_policy(profile).get("workbuddy")
    if global_since is not None:
        cutoffs.append(global_since)
    if not cutoffs:
        return {}
    candidates = [Path(configured).expanduser()] if configured else runtime_roots("workbuddy")
    roots = [Path(root).expanduser().resolve() for root in candidates if Path(root).expanduser().is_dir()]
    if not roots:
        return {}
    state_path = profile_key(profile) / "workbuddy-watch.json"
    prior = read_json(state_path, {})
    touched, scanned = {}, 0
    since = max(min(cutoffs), cfg.get("harness_watch_since", 0), now - MAX_WAIT_SECONDS)
    from itertools import islice

    for watch_root in roots:
        for slug in islice(watch_root.iterdir(), 1000):
            if not slug.is_dir() or slug.is_symlink():
                continue
            try:
                files = [p for p in islice(slug.iterdir(), 2001)
                         if p.is_file() and not p.is_symlink() and p.suffix == ".jsonl"]
            except OSError:
                continue
            for path in files:
                scanned += 1
                if scanned > 4000:
                    break
                ident = path.stem
                if not SESSION_ID.fullmatch(ident):
                    continue
                try:
                    observed = path.stat()
                except OSError:
                    continue
                if observed.st_mtime < since or not observed.st_size:
                    continue
                key = str(path)
                signature = [observed.st_mtime_ns, observed.st_size]
                if prior.get(key) == signature:
                    touched[key] = signature
                    continue
                cwd = transcripts.workbuddy_cwd(path)
                rule = project_rule(profile, cwd, runtime="workbuddy") if cwd else None
                if not rule or observed.st_mtime < rule[1]:
                    touched[key] = signature
                    continue
                if enqueue(profile, "workbuddy", {"session_id": ident, "hook_event_name": "Stop",
                                                  "cwd": cwd, "transcript_path": key}):
                    touched[key] = signature
    if touched != prior:
        atomic_json(state_path, touched)
    return {"workbuddy_scan_limited": 1} if scanned > 4000 else {}

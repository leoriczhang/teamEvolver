"""Private batch receipts and read-only reconciliation against accepted TE ranges."""
import re
from collections import Counter
from pathlib import Path
from time import time

from .local import ClientError, atomic_json, fingerprint, profile_key, project_rule, read_json


def signature(turn):
    return fingerprint(*(turn.get(key) for key in ("timestamp", "prompt_text", "response_text")))


def journal(profile, cfg, payload, *, receipt=None, preview=None, pre_scope=None):
    from .capture import exclusive
    external = payload["session_id"]
    source = payload["runtime_context"].get("client_source_id")
    path = receipt_directory(profile, cfg, source) / (fingerprint(external) + ".json")
    record = {"external_id": external, "runtime": payload["runtime"]["type"],
              "binding": [cfg["url"], cfg["tenant"], cfg["user_id"]],
              "source": payload["runtime_context"].get("client_source_id"),
              "turns": [signature(t) for t in payload["turns"]], "updated_at": time()}
    if preview:
        record["preview"] = str(preview.resolve())
    if pre_scope is not None:
        record["pre_authorization_turns"] = pre_scope
    if receipt:
        if not isinstance(receipt, dict) or not receipt.get("ingestion_id"):
            raise ClientError("TE did not return a Session receipt")
        record.update(ingestion_id=receipt["ingestion_id"], accepted_at=time())
    with exclusive(path.parent / "receipts.lock", wait=True):
        atomic_json(path, {**read_json(path, {}), **record})


def receipt_directory(profile, cfg, source):
    return profile_key(profile) / "session-receipts" / fingerprint(cfg["url"], cfg["tenant"], cfg["user_id"], source)


def remote_batches(api, user, starts, source):
    batches = {}
    for offset in range(0, len(starts), 40):
        chunk = starts[offset:offset + 40]
        after = ""
        while True:
            data = api.request("GET", "/api/session-intake/push-status", query={
                "external_id": chunk[0], "user_id": user, "batch_starts": ",".join(chunk), "after_batch": after,
                **({"source_id": source} if offset == 0 else {}),
            })[2]
            if not isinstance(data, dict) or not isinstance(data.get("coverage"), list):
                raise ClientError("TE did not return verified turn coverage; no repair was prepared")
            for row in data["coverage"]:
                batches[row["ingestion_id"]] = row
            cursor = data.get("next_batch")
            if not cursor:
                break
            if cursor <= after:
                raise ClientError("Invalid receipt pagination; no repair was prepared")
            after = cursor
    return batches.values()


def submit_preview(api, profile, cfg, doc, path):
    payload = doc["session"]
    source = payload["runtime_context"].get("client_source_id")
    external = payload["session_id"]
    if source and external.startswith("te-client-"):
        starts = doc.get("batch_starts") or [external.split(":")[0]]
        found = remote_batches(api, cfg["user_id"], starts, source)
        signatures = [signature(t) for t in payload["turns"]]
        for batch in found:
            if batch["external_id"] == external and [t["signature"] for t in batch["received"]] == signatures:
                journal(profile, cfg, payload, receipt=batch, preview=path)
                return {"ingestion_id": batch["ingestion_id"], "already_received": True}
        if {t["signature"] for b in found for t in b["received"]}.intersection(signatures):
            raise ClientError("Some preview turns are already received; reconcile the range again")
    result = api.request("POST", "/ingest_session", body=payload)[2]
    journal(profile, cfg, payload, receipt=result, preview=path)
    return result


def coverage_states(batches, source, signatures, keys, starts=()):
    received, archived, failed, uncertain = set(), set(), set(), set()
    positions = {key: i for i, key in enumerate(starts)}
    for batch in batches:
        if batch["source"] != source:
            raise ClientError("Receipt source differs from the selected Session")
        for field, values in (("received", received), ("archived", archived)):
            for evidence in batch[field]:
                values.add((evidence["key"], evidence["signature"]))
        if batch.get("status") in {"failed", "rejected"}:
            failed.update((e["key"], e["signature"]) for e in batch["received"])
        # Older packets know only their starting turn. If the evidence no longer agrees,
        # don't treat changed/unidentifiable rows in that interval as safe to resend.
        start = positions.get(batch.get("external_id", "").split(":")[0])
        if start is not None and any(e["key"] is None for e in batch["received"]):
            uncertain.update(range(start, start + len(batch["received"])))
    counts = Counter(signatures)
    received_keys = {key for key, _ in received if key}
    for i, (key, sig) in enumerate(zip(keys, signatures)):
        def matches(values):
            return (key, sig) in values or (counts[sig] == 1 and (None, sig) in values)
        if matches(archived):
            yield "archived"
        elif matches(failed):
            yield "needs_review"
        elif matches(received):
            yield "accepted"
        elif key in received_keys or (None, sig) in received or i in uncertain:
            yield "needs_review"
        else:
            yield "missing"


def reconcile(api, profile, cfg, args):
    from . import bundles, capture, transcripts

    if getattr(args, "source_id", None):
        if args.file or args.id or not re.fullmatch("[0-9a-f]{64}", args.source_id):
            raise ClientError("Choose a single original Session fingerprint, or a transcript file and --id")
        matches = set()
        for runtime in ("codex", "claude-code"):
            if args.runtime and args.runtime != runtime:
                continue
            root = Path((cfg.get("transcript_roots") or {}).get(runtime) or capture.runtime_root(runtime))
            for p in root.glob("**/rollout-*.jsonl" if runtime == "codex" else "*/*.jsonl"):
                ident = p.stem
                if runtime == "codex":
                    suffix = re.search(r"([a-fA-F0-9]{8}-[a-fA-F0-9-]{27})$", ident)
                    if not suffix:
                        continue
                    ident = suffix[1]
                if fingerprint(runtime, ident) == args.source_id and capture.allowed_source(str(p), runtime, cfg):
                    matches.add((runtime, ident, p))
        for path in (profile_key(profile) / "capture-sources").glob("*.json"):
            item = read_json(path)
            if fingerprint(item["runtime"], item["id"]) == args.source_id:
                if p := capture.allowed_source(item["path"], item["runtime"], cfg, profile):
                    if p.is_file():
                        matches.add((item["runtime"], item["id"], p))
        if len(matches) != 1:
            raise ClientError("No unique original transcript here; run on the source computer or specify file and --id")
        args.runtime, args.id, args.file = matches.pop()
    elif not (args.file and args.id and args.runtime):
        raise ClientError("Supply the original file, --runtime and --id, or use --source-id on the original computer")
    native = [t for t in transcripts.parse(args.file, args.runtime, args.id)
              if t.start and t.completed >= t.start and any(t.prompts) and t.response]
    if not native:
        raise ClientError("No completed turns found for this file and original Session ID")
    source = fingerprint(args.runtime, args.id)
    starts = ["te-client-" + fingerprint(cfg["user_id"], source, t.key) for t in native]
    signatures = [signature(transcripts.adapt_turn(t, 1, "omit", lambda *args: None)) for t in native]
    keys = [fingerprint(source, t.key) for t in native]
    batches = remote_batches(api, cfg["user_id"], list(dict.fromkeys(starts)), source)
    coverage = list(coverage_states(batches, source, signatures, keys, starts))
    binding = [cfg["url"], cfg["tenant"], cfg["user_id"]]
    previews = set()
    for path in receipt_directory(profile, cfg, source).glob("*.json"):
        record = read_json(path)
        if (record.get("source") == source and record.get("binding") == binding and record.get("preview")
                and Path(record["preview"]).is_file()):
            previews.update(record["turns"])
    statuses = []
    waiting = {row["root"]: row["since"] for path in (profile_key(profile) / "capture-inbox").glob("*.json")
               if (row := read_json(path)) and row.get("runtime") == args.runtime and row.get("id") == args.id
               and row.get("key") == capture._marker(cfg, args.runtime, args.id, (row["root"], row["since"]),
                                                     row.get("turn_key"))}
    ranges, current = [], []
    for i, (turn, sig, known_state) in enumerate(zip(native, signatures, coverage), 1):
        rule = project_rule(profile, turn.cwd, runtime=args.runtime)
        scoped = bool(rule and transcripts.project_turns([turn], rule[0], 0))
        state = "outside_scope" if not scoped else "before_authorization" if turn.start < rule[1] else "missing"
        if known_state != "missing":
            state = known_state
        elif state == "missing" and waiting.get(rule[0]) == rule[1]:
            state = "waiting"
        statuses.append({"turn": i, "state": state, "local_preview": sig in previews})
        eligible = state == "missing" or (state == "before_authorization" and args.include_history)
        if eligible:
            current.append(i)
        elif current:
            ranges.append(current)
            current = []
    if current:
        ranges.append(current)
    prepared = []
    if args.preview_dir:
        known = bundles.skill_observer(profile)
        for indices in ranges:
            start, end = indices[0], indices[-1]
            payload = transcripts.envelope(args.runtime, args.id, cfg["user_id"], native[start - 1:end],
                                           known=known, tool_content=cfg.get("tool_content", "text"))
            path = args.preview_dir / f"{source[:12]}-turns-{start}-{end}.json"
            doc = {"binding": binding, "session": payload, "batch_starts": starts[start - 1:end]}
            if path.is_symlink() or (path.exists() and read_json(path) != doc):
                raise ClientError(f"Existing preview differs: {path.name}")
            atomic_json(path, doc)
            journal(profile, cfg, payload, preview=path)
            prepared.append(str(path))
    return {"completed_turns": len(native), "turns": statuses, "previews": prepared, "uploaded": False}

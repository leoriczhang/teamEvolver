"""Generate the change brief and replay comparison summaries for the daily report."""

import json
from collections import Counter
from datetime import datetime

from openai import APIError

from team_replay.history import report_replay
from team_replay.repository import ReplayRepository
from team_skills.evolution.agent.contract import extract_json_object
from team_skills.evolution.model import model_for
from team_skills.evolution.repository import EvolutionRepository
from team_skills.library.publication_policy import canonical_experience_path, experience_path
from team_skills.reports.queries import DailyReportQueries
from teamEvolver.prompts.skills.daily_report import BRIEF_RETRY, EXPERIENCE_BRIEF, REPLAY_SUMMARY, RETRY, SKILL_BRIEF
from teamEvolver.runtime import HandlerResult

REPLAY_SCHEMA_VERSION = 1
BRIEF_SCHEMA_VERSION = 1
CATEGORIES = {
    (True, False): "regressed", (False, False): "unresolved",
    (True, True): "retained", (False, True): "improved",
}
ACTIONS = {"added", "modified", "deleted"}
CHANGE_EVENTS = {"created", "revised", "published"}


def _observations(runs):
    for run in runs:
        members = sorted((member["skill_name"], member["revision"]) for member in run["members"])
        for case in run["cases"]:
            historical = case["baseline"]["source"] == "original_session"
            baseline = "original_session" if historical else run["baseline_versions"] or "unversioned_baseline"
            for check in case["checks"]:
                yield {
                    "category": CATEGORIES[check["before"], check["after"]],
                    "scope": {"candidate": members, "baseline": baseline},
                    "run_id": run["run_id"], "case_id": case["case_id"],
                    "case": case["title"] or run["title"],
                    "independent_case": (case["baseline"]["session_id"] if historical else None) or case["case_id"],
                    "requirement": check["text"][:1000],
                    "before": check["before_evidence"][:1200], "after": check["after_evidence"][:1200],
                }


def _validated_groups(raw, observations):
    decoded = json.loads(extract_json_object(raw) or "{}")
    groups = decoded.get("groups")
    if not isinstance(groups, list):
        raise ValueError("missing AI summary groups")
    pending = set(observations)
    output = {key: [] for key in CATEGORIES.values()}
    for group in groups:
        title, finding, refs = group["title"], group["finding"], group["references"]
        if not (isinstance(title, str) and 0 < len(title.strip()) <= 120
                and isinstance(finding, str) and 0 < len(finding.strip()) <= 400
                and isinstance(refs, list) and refs):
            raise ValueError("invalid AI summary group")
        if any(type(ref) is not int or ref not in pending for ref in refs) or len(refs) != len(set(refs)):
            raise ValueError("unknown or repeated AI citation")
        rows = [observations[ref] for ref in refs]
        category, scope = rows[0]["category"], rows[0]["scope"]
        if any(row["category"] != category or row["scope"] != scope for row in rows):
            raise ValueError("AI group mixed categories or version ranges")
        pending.difference_update(refs)
        # Retried runs on the same original session/case do not add independent evidence.
        cases = {row["independent_case"] for row in rows}
        output[category].append({
            "title": title.strip(), "finding": finding.strip(), "case_count": len(cases),
            "evidence": [{key: row[key] for key in ("run_id", "case_id", "case", "requirement", "before", "after")}
                         for row in rows],
        })
    if pending:
        raise ValueError("AI summary omitted evidence")
    return output


async def summarize(llm, runs):
    observations = dict(enumerate(_observations(runs), 1))
    output = {key: [] for key in CATEGORIES.values()}
    # Keep each request bounded by grouping a manageable number of requirements.
    # Keep the same version and category together so the model can merge examples.
    scopes = {}
    for ref, row in observations.items():
        scope = json.dumps(row["scope"], sort_keys=True, ensure_ascii=False)
        scopes.setdefault((scope, row["category"]), []).append(ref)
    ordered = [ref for refs in scopes.values() for ref in refs]
    for index in range(0, len(ordered), 40):
        batch = {ref: observations[ref] for ref in ordered[index:index + 40]}
        data = [{**{key: row[key] for key in ("category", "scope", "requirement", "before", "after")},
                 "reference": ref} for ref, row in batch.items()]
        messages = [{"role": "system", "content": REPLAY_SUMMARY},
                    {"role": "user", "content": json.dumps(data, ensure_ascii=False)}]
        for attempt in range(2):
            raw = await llm.chat(
                messages, response_format={"type": "json_object"}, max_tokens=8192,
                total_timeout_seconds=150, trace_name="skill.evolution.daily_report",
            )
            try:
                groups = _validated_groups(raw, batch)
            except (ValueError, TypeError, AttributeError, KeyError):
                if attempt:
                    raise ValueError("AI daily replay summary did not cite the evidence correctly") from None
                messages = [*messages, {"role": "user", "content": RETRY}]
            else:
                for category, entries in groups.items():
                    output[category].extend(entries)
                break
    return output


async def run_daily_summary(task, services, payload):
    start, end = (datetime.fromisoformat(payload[key]) for key in ("start", "end"))
    repo = ReplayRepository(services.tx)
    runs = []
    for run_id in payload["run_ids"]:
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            record = await repo.get(conn, "skill", run_id)
        if record["finished_at"] and start <= record["finished_at"] < end and (run := report_replay(record)):
            runs.append(run)
    if len(runs) != len(payload["run_ids"]):
        return HandlerResult.fail("daily_report_replay_evidence_changed")
    model = await model_for(services, task.tenant_id, payload["model"])
    groups = await summarize(model, runs)
    result = {"run_ids": payload["run_ids"], "groups": groups}
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        await EvolutionRepository(services.tx).finish(conn, task.task_id, result)
    return HandlerResult.succeed(task.task_id)


def _event_key(item):
    return f"{item['candidate_id']}:{item['seq']}"


def brief_inputs(events):
    skill_files, notes = [], {}
    incomplete = False
    revisions = set()
    # Summarize a revision once even if it was also published in this window.
    # Process creation/revision first so the publication cannot repeat a note.
    for item in sorted(events, key=lambda item: (item["kind"] == "published", item["created_at"], item["seq"])):
        if item["kind"] not in CHANGE_EVENTS:
            continue
        changes = item["prompt_changes"]
        if changes is None:
            incomplete = True
            continue
        revision = (item["candidate_id"], item["revision"])
        if revision in revisions:
            continue
        revisions.add(revision)
        scope = {"event_key": _event_key(item), "skill": item["skill_name"], "revision": item["revision"]}
        evidence = changes.get("brief_evidence")
        if evidence is None:
            files = changes["files"]
            incomplete |= len(files) < changes["file_count"]
            evidence = {"skill_files": [], "added_experiences": []}
            for file in files:
                path, status, excerpt = (file[key] for key in ("path", "status", "excerpt"))
                if not experience_path(path):
                    if excerpt:
                        evidence["skill_files"].append({"path": path, "status": status, "evidence": "\n".join(excerpt)})
                elif status == "added":
                    body = "\n".join(line[1:] for line in excerpt if line.startswith("+"))
                    evidence["added_experiences"].append({"path": path, "excerpt": body})
        skill_files.extend({**scope, **file} for file in evidence["skill_files"])
        for note in evidence["added_experiences"]:
            key = (scope["skill"], canonical_experience_path(note["path"]))
            notes.setdefault(key, {**scope, **note})
    return skill_files, list(notes.values()), incomplete


def _text(value, limit, *, nullable=False):
    if nullable and value is None:
        return None
    if not isinstance(value, str) or not 0 < len(value.strip()) <= limit:
        raise ValueError("invalid daily brief text")
    return " ".join(value.split())


def _validate(raw, kind, references):
    rows = json.loads(extract_json_object(raw) or "{}").get(kind)
    if not isinstance(rows, list):
        raise ValueError("missing daily brief rows")
    output, seen, counts = [], set(), Counter()
    for row in rows:
        ref = row["reference"]
        if type(ref) is not int or ref not in references:
            raise ValueError("unknown daily brief reference")
        source = references[ref]
        if kind == "experiences":
            if ref in seen:
                raise ValueError("duplicate experience reference")
            seen.add(ref)
            output.append((ref, _text(row["text"], 220, nullable=True)))
        else:
            action, text = row["action"], _text(row["text"], 180)
            if action not in ACTIONS or source["status"] not in {"modified", action}:
                raise ValueError("daily brief action disagrees with file status")
            event = source["event_key"]
            counts[event] += 1
            if counts[event] > 5 or (event, text) in seen:
                raise ValueError("too many or repeated Skill changes in one revision")
            seen.add((event, text))
            output.append({"event_key": event, "skill": source["skill"], "path": source["path"],
                           "action": action, "text": text})
    if kind == "experiences" and seen != references.keys():
        raise ValueError("missing experience reference")
    return output


async def _ask(llm, prompt, kind, references, *, omit=()):
    data = [{"reference": ref, **{k: v for k, v in row.items() if k not in omit}} for ref, row in references.items()]
    messages = [{"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(data, ensure_ascii=False)}]
    for attempt in range(2):
        raw = await llm.chat(
            messages, response_format={"type": "json_object"}, max_tokens=4096,
            total_timeout_seconds=90, trace_name=f"skill.evolution.daily_brief.{kind}",
        )
        try:
            return _validate(raw, kind, references)
        except (ValueError, TypeError, AttributeError, KeyError):
            if attempt:
                raise ValueError("invalid daily brief model output") from None
            messages.append({"role": "user", "content": BRIEF_RETRY})


def _skill_batches(files):
    """Keep each revision together and bound the amount of diff text per request."""
    batch, size, start = {}, 0, 0
    while start < len(files):
        end = start + 1
        while end < len(files) and files[end]["event_key"] == files[start]["event_key"]:
            end += 1
        cost = sum(len(row["evidence"]) for row in files[start:end])
        if batch and size + cost > 26000:
            yield batch
            batch, size = {}, 0
        batch.update(enumerate(files[start:end], start + 1))
        size += cost
        start = end
    if batch:
        yield batch


async def summarize_brief(llm, files, notes, read_bodies):
    changes, experiences, unavailable = [], [], []
    try:
        for batch in _skill_batches(files):
            changes.extend(await _ask(llm, SKILL_BRIEF, "changes", batch))
    except (APIError, TimeoutError, RuntimeError, ValueError):
        unavailable.append("changes")
    for offset in range(0, len(notes), 8):
        batch = notes[offset:offset + 8]
        texts = {}
        if "experiences" not in unavailable:
            hashes = sorted({note["sha256"] for note in batch if note.get("sha256")})
            bodies = await read_bodies(hashes) if hashes else {}
            referenced = {
                ref: {**note, "body": body} for ref, note in enumerate(batch, 1)
                if (body := (bodies.get(note.get("sha256")) or note.get("excerpt") or "").strip())
            }
            try:
                if referenced:
                    texts = dict(await _ask(llm, EXPERIENCE_BRIEF, "experiences", referenced,
                                            omit=("sha256", "excerpt", "event_key")))
            except (APIError, TimeoutError, RuntimeError, ValueError):
                unavailable.append("experiences")
        experiences.extend(
            {**{key: note[key] for key in ("path", "skill", "event_key")}, "text": texts.get(ref)}
            for ref, note in enumerate(batch, 1)
        )
    return {"changes": changes, "experiences": experiences, "unavailable": unavailable}


async def run_daily_brief(task, services, payload):
    start, end = (datetime.fromisoformat(payload[key]) for key in ("start", "end"))
    queries = DailyReportQueries(services.tx)
    tenant = task.tenant_id
    keys = payload["event_keys"]
    events = []
    for offset in range(0, len(keys), 50):
        async with services.tx.tenant_tx(tenant) as conn:
            page = await queries.read(conn, tenant_id=tenant, start=start, end=end, section="brief",
                                      limit=50, offset=offset, summary_keys=keys)
        events.extend(page["events"])
    if sorted(_event_key(item) for item in events) != keys:
        return HandlerResult.fail("daily_report_revision_evidence_changed")
    files, notes, incomplete = brief_inputs(events)

    async def read_bodies(hashes):
        async with services.tx.tenant_tx(tenant) as conn:
            return await queries.experience_bodies(conn, tenant, hashes)

    model = await model_for(services, tenant, payload["model"]) if files or notes else None
    result = await summarize_brief(model, files, notes, read_bodies)
    result.update(event_keys=keys, historical_incomplete=incomplete)
    async with services.tx.tenant_tx(tenant) as conn:
        await services.tasks.require_current(conn, task)
        await EvolutionRepository(services.tx).finish(conn, task.task_id, result)
    return HandlerResult.succeed(task.task_id)

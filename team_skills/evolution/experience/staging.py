"""Stage evidence-derived notes in the Skill's single publication candidate."""
import logging

from openai import APIError

from team_skills.candidates.repository import CandidateRepository
from team_skills.commands import enqueue_command
from team_skills.evolution.experience.notes import (
    experience_filename,
    experience_title,
    legacy_experience_path,
    normalize_experience_directory,
    normalize_experience_paths,
    review_bundle,
)
from team_skills.evolution.experience.topics import apply_experience_topics
from team_skills.evolution.methodology import MethodologyOutputError
from team_skills.evolution.rebase import candidate_on_head, same_identity
from team_skills.evolution.repository import digest
from team_skills.library.bundle import diff_skill_bundles, encode_bundle_payload
from team_skills.library.experience_index import sync_experience_index
from team_skills.library.publication_policy import (
    canonical_experience_path,
    experience_path,
    has_experience_entry,
)
from team_skills.library.repository import SkillLibraryError, validate_bundle
from team_skills.library.store import evolution_skill_unmounted

logger = logging.getLogger(__name__)


def add_notes(target, notes, limits, *, published=None):
    try:
        normalized = normalize_experience_directory(target)
    except ValueError as exc:
        return None, [], str(exc)
    seen = {body.strip() for files in (target, published or {}) for path, body in files.items()
            if experience_path(path)}
    occupied = set(normalized) | {canonical_experience_path(path) for path in (published or {})}
    additions = []
    for note in notes:
        path, markdown = canonical_experience_path(note["path"]), note["markdown"]
        content = markdown.encode().strip()
        if content in seen:
            continue
        if legacy_experience_path(path) or path in occupied:
            title = experience_title(markdown)
            if not title:
                return None, [], "missing_experience_title"
            path = experience_filename(title, occupied)
        occupied.add(path)
        seen.add(content)
        additions.append({**note, "path": path})
    if not additions and target == normalized:
        return target, [], "already_staged"
    bundle, status = review_bundle(target, additions, max_file_bytes=limits.max_file_bytes, add_entry=True)
    return bundle, additions, status


async def stage_experience(conn, tx, *, tenant_id, head, published, notes, limits, actor, command_id=""):
    """The caller holds the Skill head lock. Publication is always a separate human action."""
    repo, live, target, fusion, status = await _target(conn, tx, head, published)
    if status:
        return live, status
    bundle, additions, status = add_notes(target, notes, limits, published=published)
    return await _write(conn, repo, live, target, fusion, bundle, additions, status, tenant_id=tenant_id,
                        head=head, published=published, limits=limits, actor=actor, command_id=command_id)


async def _target(conn, tx, head, published):
    name = head["name"]
    repo = CandidateRepository(tx)
    live = await repo.live_for_skill(conn, name)
    if live and not same_identity(live, head):
        return repo, live, None, {}, "candidate_identity_changed"
    if live and (live["validate_task_id"].startswith("ma-skill:") or live["decision"].get("status") == "accepted"):
        return repo, live, None, {}, "publication_in_progress"
    target, fusion = (await candidate_on_head(conn, tx, item=live, head=head, latest=published)
                      if live else (published, {}))
    if live and has_experience_entry(published) and not has_experience_entry(target):
        return repo, live, None, {}, "experience_entry_conflict"
    return repo, live, target, fusion, ""


def _apply(target, operations, limits):
    bundle = dict(target)
    for op in operations:
        path, action = op["path"], op["action"]
        if action == "covered":
            continue
        data = op["markdown"].encode()
        if action == "extend":
            if data.strip() in bundle[path]:
                continue
            data = bundle[path].rstrip() + b"\n\n" + data.strip() + b"\n"
        bundle[path] = data
        if len(bundle[path]) > limits.max_file_bytes:
            raise MethodologyOutputError("Consolidated experience exceeds the file size limit")
    if bundle != target:
        bundle = sync_experience_index(bundle, target)
        if len(bundle["SKILL.md"]) > limits.max_file_bytes:
            raise MethodologyOutputError("Experience index exceeds the file size limit")
    return bundle


def _head_key(head):
    return tuple((head or {}).get(k) for k in (
        "backend", "skill_id", "connection_id", "version", "evolution_reset_at", "deleted",
    ))


def _indexed_notes(notes, target, remembered):
    """Reuse previous semantic resolutions even after the target note has been rewritten."""
    covered, pending = [], []
    for note in notes:
        keys = note.get("inputs") or [digest(note["markdown"].strip())]
        paths = {remembered.get(key) for key in keys}
        if len(paths) == 1 and (path := next(iter(paths))) in target and experience_path(path):
            covered.append({**note, "action": "covered", "path": path, "inputs": keys})
        else:
            pending.append(note)
    return covered, pending


async def _topic_preview(
    task, services, *, head, published, notes, limits, config, topics_only=False, candidate_id="",
):
    composer = getattr(services, "extras", {}).get("skill_experience_topic_merger")
    if composer is None or config is None:
        return None
    tx = services.tx
    async with tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        repo, live, target, _, status = await _target(conn, tx, head, published)
        if status or (candidate_id and (live or {}).get("candidate_id") != candidate_id):
            return None
        _, prior, _, pending = await _experience_inputs(
            conn, repo, head, live, published, target, notes,
        )
        current = ((live or {}).get("detail") or {}).get("experience_batch") or {}
        topic_paths = set(prior.get("topic_paths", ())) | set(current.get("topic_paths", ()))
    try:
        bundle, additions, _ = add_notes(target, pending, limits, published=published)
        if bundle is None:
            return None
        if not topics_only and not additions:
            return None
        groups = await composer(
            name=head["name"], bundle=bundle, config=config, topic_paths=topic_paths,
            required_paths={note["path"] for note in additions},
        )
        if groups:
            merged, aliases = apply_experience_topics(bundle, groups, limits)
            validate_bundle(head["name"], merged, limits)
            return bundle, merged, aliases, False
        return bundle, bundle, {}, False
    except (APIError, SkillLibraryError, RuntimeError, TimeoutError, ValueError) as exc:
        cause = exc.__cause__
        reason = next((str(err) for err in (exc, cause)
                       if isinstance(err, (MethodologyOutputError, TimeoutError)) and str(err)),
                      type(exc).__name__)
        logger.warning("Topic merge skipped for %s: %s", head["name"], reason)
        if not topics_only and isinstance(cause or exc, TimeoutError):
            # The validated notes can enter the candidate while topic composition
            # remains available as a separate maintenance action.
            return bundle, bundle, {}, True
        if topics_only or notes:
            raise MethodologyOutputError("Topic merge could not be completed") from exc
    return None


async def _experience_inputs(conn, repo, head, live, published, target, notes):
    previous = await repo.published_for_head(conn, head) if any(map(experience_path, published)) else None
    prior = ((previous or {}).get("detail") or {}).get("experience_batch") or {}
    remembered = {**prior.get("incorporated", {}),
                  **((live or {}).get("detail", {}).get("experience_batch") or {}).get("incorporated", {})}
    operations, pending = _indexed_notes(notes, target, remembered)
    return previous, prior, operations, pending


async def stage_distilled_experience(
    task, services, *, library, head, published, notes, limits, actor, config=None, topics_only=False, candidate_id="",
):
    """Stage grounded notes, optionally replacing related files with a verified Topic draft."""
    tx = services.tx
    preview = await _topic_preview(
        task, services, head=head, published=published, notes=notes, limits=limits, config=config,
        topics_only=topics_only, candidate_id=candidate_id,
    )
    if await evolution_skill_unmounted(tx, head):
        return None, "skill_unmounted", None, {}, {}
    async with tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        latest = await library.lock_evolution_head(conn, head["name"])
        if _head_key(latest) != _head_key(head) or not latest or latest.get("deleted"):
            return None, "baseline_changed", None, {}, {}
        baseline = await library.read_version_bundle(conn, head["name"], head["version"])
        if baseline != published:
            return None, "baseline_changed", None, {}, {}
        repo, live, target, fusion, status = await _target(conn, tx, latest, baseline)
        if status:
            return live, status, None, {}, {}
        if candidate_id and (live or {}).get("candidate_id") != candidate_id:
            return None, "candidate_replaced", None, {}, {}
        previous, prior, operations, pending = await _experience_inputs(
            conn, repo, head, live, published, target, notes,
        )
        bundle, additions, status = add_notes(target, pending, limits, published=published)
        if bundle is None:
            return live, status, None, {}, {}
        if topics_only and preview is None:
            return live, "no_topics_to_merge", bundle, {}, {}
        if (additions and preview is None and config is not None
                and services.extras.get("skill_experience_topic_merger")):
            return live, "candidate_changed", None, {}, {}
        if preview is not None and preview[0] != bundle:
            return live, "candidate_changed", None, {}, {}
        by_content = {body.strip(): path for path, body in bundle.items() if experience_path(path)}
        for note in pending:
            if path := by_content.get(note["markdown"].encode().strip()):
                operations.append({**note, "path": path, "inputs": note.get("inputs")
                                   or [digest(note["markdown"].strip())]})
        aliases = {}
        if preview is not None and preview[0] == bundle:
            _, bundle, aliases, deferred = preview
        else:
            deferred = False
        # Keep every incoming source mapped to the final Topic path.
        final_path = _experience_path_resolver(target, aliases)
        indexed = {key: final_path(op["path"]) for op in operations for key in op["inputs"]}
        batch = experience_batch(live, target, bundle, operations, prior, aliases=aliases)
        if bundle == target:
            owner = live or previous
            if owner and owner["detail"].get("experience_batch") != batch:
                await repo.record_experience_batch(conn, owner, batch)
            return live, "no_topics_to_merge" if topics_only else "already_staged", bundle, indexed, batch
        candidate, status = await _write(
            conn, repo, live, target, fusion, bundle, operations or additions, status, tenant_id=task.tenant_id,
            head=head, published=published, limits=limits, actor=actor, command_id=task.task_id, published_batch=prior,
            batch=batch,
        )
        if deferred and candidate:
            await _queue_topic_retry(conn, services, task.tenant_id, head, candidate, config)
        return candidate, status, bundle, indexed, batch


async def _queue_topic_retry(conn, services, tenant_id, head, candidate, config):
    command_id = "experience:topic-retry:" + digest([candidate["candidate_id"], candidate["revision"]])[:32]
    request = {
        "target_skill": head["name"], "connection_id": head.get("connection_id") or "",
        "merge_topics": True, "candidate_id": candidate["candidate_id"],
    }
    await enqueue_command(
        conn, services, tenant_id=tenant_id, command_id=command_id, kind="skill.experience", request=request,
        payload={**request, "team_target": head.get("backend") != "managed-agents", "notes": [],
                 "actor": "experience-topic-retry", "config": config.config, "config_revision": config.revision},
    )


async def published_experience_batch(conn, repo, head):
    """Read provenance from the Candidate tied to exactly this published version."""
    candidate = await repo.published_for_head(conn, head)
    return ((candidate or {}).get("detail") or {}).get("experience_batch") or {}


def _experience_path_resolver(target, aliases):
    _, renamed = normalize_experience_paths(target)
    aliases = aliases or {}

    def final_path(path):
        canonical = canonical_experience_path(path)
        resolved = renamed.get(path, renamed.get(canonical, canonical))
        return aliases.get(resolved, resolved)

    return final_path


def experience_batch(live, target, bundle, additions, published_batch, *, aliases=None):
    batch = live["detail"].get("experience_batch", {}) if live else {}
    published_batch = published_batch or {}
    final_path = _experience_path_resolver(target, aliases)
    refs = {}
    for entry in [*published_batch.get("sources", []), *batch.get("sources", []), *additions]:
        path = final_path(entry["path"])
        if path not in bundle:
            continue
        by_turn = refs.setdefault(path, {})
        for source in entry["sources"]:
            by_turn.setdefault((source["session_id"], source["turn"]), source)
    sources = [{"path": path, "sources": list(by_turn.values())} for path, by_turn in refs.items()]
    indexed = {**published_batch.get("incorporated", {}), **batch.get("incorporated", {}),
               **{key: op["path"] for op in additions for key in op.get("inputs", [])}}
    indexed = {key: final_path(path) for key, path in indexed.items() if final_path(path) in bundle}
    topics = {
        final_path(path) for path in [*published_batch.get("topic_paths", []), *batch.get("topic_paths", []),
                                     *(aliases or {}).values()]
        if final_path(path) in bundle
    }
    return {**batch, "sources": sources, "incorporated": indexed,
            **({"topic_paths": sorted(topics)} if topics or "topic_paths" in batch else {})}


async def _write(conn, repo, live, target, fusion, bundle, additions, status, *, tenant_id, head,
                 published, limits, actor, command_id, published_batch=None, batch=None):
    if bundle is None or bundle == target:
        return live, status
    name = head["name"]
    if batch is None:
        batch = experience_batch(live, target, bundle, additions, published_batch)
    sources = batch["sources"]
    detail = {**fusion, "bundle_diff": diff_skill_bundles(published, bundle), "static_validation": {},
              "experience_batch": batch,
              "experience": {"sources": sources}}
    if live:
        candidate = await repo.rebase(conn, tenant_id=tenant_id, item=live, bundle=bundle, limits=limits,
                                      base_version=head["version"], detail=detail, actor=actor)
    else:
        detail.update(rationale=("Consolidate published experience by topic" if not additions
                                 else "Optional experience distilled from verified user turns"),
                      session_ids=sorted({s["session_id"] for n in sources for s in n["sources"]}),
                      generation={"command_id": command_id, "actor": actor})
        if head.get("backend") == "managed-agents":
            detail["baseline_identity"] = {k: head[k] for k in ("backend", "skill_id", "connection_id", "version")}
            detail["baseline_bundle"] = encode_bundle_payload(published)
        candidate = await repo.create(conn, tenant_id=tenant_id, skill_name=name, bundle=bundle,
                                      base_version=head["version"], limits=limits, detail=detail, actor=actor)
    source_ids = {row["path"]: sorted({ref["session_id"] for ref in row["sources"]}) for row in sources}
    await repo.record_topic_changes(
        conn, tenant_id=tenant_id, candidate=candidate,
        paths={path: source_ids.get(path, []) for path, body in bundle.items()
               if experience_path(path) and target.get(path) != body},
    )
    return candidate, "merged_into_candidate" if live else "candidate_created"

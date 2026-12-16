"""Generate reviewable Prompt edits from independent archived MA Sessions."""

import asyncio
import json

from openai import APIStatusError

from session_ingestion.schemas import session_payload_hash
from teamEvolver.managed_agents import MAError
from teamEvolver.observability.langfuse import private_trace_content
from teamEvolver.prompts.ma.evolution import (
    SYSTEM_PROMPT_EVOLUTION,
    SYSTEM_PROMPT_NORMALIZATION,
    SYSTEM_PROMPT_NORMALIZATION_REVIEW,
)
from teamEvolver.runtime import HandlerResult, TaskAttemptStopped

from .commands import enqueue
from .prompt_context import agent_prompt, client_for
from .repository import MARepository
from .schemas import canonical, digest

KIND = "ma.prompt"
SOURCE_LIMIT = 16
ACTIVE = {"queued", "running", "retry_wait", "waiting_external", "reconciling"}


async def evidence_sources(conn, repo, connection_id):
    rows = await conn.fetch(
        "SELECT session_id,content_ref,content_hash FROM ("
        "SELECT DISTINCT ON (meta->>'ma_parent_session_id') session_id,content_ref,content_hash,business_time "
        f"FROM {repo.schema}.sessions WHERE meta->>'ma_connection_id'=$1 "
        "AND NULLIF(meta->>'ma_parent_session_id','') IS NOT NULL "
        "AND content_ref<>'' AND content_hash<>'' AND judge->>'source'='llm' "
        "ORDER BY meta->>'ma_parent_session_id',business_time DESC NULLS LAST,ingested_at DESC,session_id DESC"
        ") s ORDER BY business_time DESC NULLS LAST,session_id DESC LIMIT $2",
        connection_id, SOURCE_LIMIT,
    )
    return [dict(row) for row in rows]


async def schedule_prompt(conn, services, connection, config, now):
    tenant, ident = connection["tenant_id"], connection["connection_id"]
    repo = MARepository(services.tx)
    previous = await conn.fetchrow(
        f"SELECT o.created_at,o.input->'request'->>'source_hash' AS source_hash,t.status "
        f"FROM {repo.schema}.ma_operations o JOIN {repo.schema}.worker_tasks t "
        "ON t.tenant_id=o.tenant_id AND t.task_id=o.operation_id "
        "WHERE o.connection_id=$1 AND o.kind=$2 "
        "AND (coalesce(o.input->'request'->>'mode','evolve')='evolve' OR t.status=ANY($3::text[])) "
        "ORDER BY o.created_at DESC LIMIT 1",
        ident, KIND, sorted(ACTIVE),
    )
    interval = max(60, min(604800, int(config.get("evolution_interval_seconds") or 600)))
    if previous and (previous["status"] in ACTIVE or (now - previous["created_at"]).total_seconds() < interval):
        return
    sources = await evidence_sources(conn, repo, ident)
    if len(sources) < 2:
        return
    source_hash = digest([connection["revision"], sources])
    if previous and source_hash == previous["source_hash"]:
        return
    await enqueue(conn, services, tenant_id=tenant, connection_id=ident, kind=KIND,
                  body={"sources": sources, "source_hash": source_hash})


async def evidence_for(payloads, sources, connection_id, baseline):
    from team_skills.evolution.experience.evidence import turn_evidence

    cases, parents = [], set()
    for source in sources:
        try:
            session = await asyncio.to_thread(payloads.get_session, source["content_ref"])
        except (FileNotFoundError, KeyError):
            continue
        if session_payload_hash(session) != source["content_hash"]:
            continue
        runtime, meta = session.get("runtime") or {}, session.get("meta") or {}
        graph = runtime.get("agent_graph") or {}
        parent = meta.get("ma_parent_session_id") or (session.get("runtime_context") or {}).get("source_session_id")
        if (runtime.get("type") != "managed-agents" or runtime.get("connection_id") != connection_id
                or graph.get("entry_agent_id") != baseline["id"] or not parent or parent in parents):
            continue
        historical = agent_prompt(baseline["id"], (graph.get("agents") or {}).get(baseline["id"]) or {})
        if not historical or not historical["system"].strip():
            continue
        lines = []
        turns = session.get("turns") or []
        selected = turns if len(turns) <= 5 else turns[:2] + turns[-3:]
        for turn in selected:
            if not isinstance(turn, dict):
                continue
            evidence = turn_evidence(turn)
            lines.extend([{"role": key, "text": evidence[key]} for key in ("user", "assistant") if evidence[key]])
            lines.extend({"role": "tool_error", "text": error} for error in evidence["tool_errors"][:3])
            lines.extend({"role": "tool_result", "text": receipt["tool"] + ": " + receipt["result"]}
                         for receipt in evidence["tool_receipts"][-2:] if receipt["result"])
        if lines:
            parents.add(parent)
            cases.append({"session_id": source["session_id"], "agent_version": historical["version"], "lines": lines,
                          "prompt_sha256": historical["sha256"], "effective_system": historical["system"]})
        if len(cases) >= 8:
            break
    return cases


def validate_proposal(text, cases, proposal, *, mode="evolve"):
    source_lines = {case["session_id"]: [line["text"] for line in case["lines"]] for case in cases}
    source_prompts = {case["session_id"]: case["effective_system"] for case in cases}
    if not isinstance(proposal, dict) or not isinstance(proposal.get("summary"), str):
        raise ValueError("invalid_prompt_proposal")
    edits = proposal.get("edits")
    normalize = mode == "normalize"
    if not isinstance(edits, list) or len(edits) > (12 if normalize else 3) or not proposal["summary"].strip():
        raise ValueError("invalid_prompt_proposal")
    checked, spans = [], []
    for edit in edits:
        if not isinstance(edit, dict):
            raise ValueError("invalid_prompt_edit")
        before, after, reason = (edit.get(k) for k in ("before", "after", "reason"))
        if (not all(isinstance(v, str) for v in (before, after, reason)) or not before.strip()
                or before == after or len(before) > (6000 if normalize else 2500)
                or len(after) > (7000 if normalize else 3500) or not reason.strip()
                or text.count(before) != 1):
            raise ValueError("invalid_prompt_edit")
        start = text.index(before)
        end = start + len(before)
        if any(start < b and a < end for a, b in spans):
            raise ValueError("overlapping_prompt_edits")
        spans.append((start, end))
        citations = edit.get("evidence")
        if normalize and citations == []:
            checked.append({"before": before, "after": after, "reason": reason[:600], "evidence": []})
            continue
        if normalize:
            raise ValueError("invalid_normalization_evidence")
        if not isinstance(citations, list) or not 2 <= len(citations) <= 8:
            raise ValueError("invalid_prompt_citations")
        exact = []
        for citation in citations:
            if not isinstance(citation, dict):
                raise ValueError("invalid_prompt_citations")
            sid, quote = citation.get("session_id"), citation.get("quote")
            if (not isinstance(sid, str) or not isinstance(quote, str) or not quote.strip()
                    or len(quote) > 240 or not any(quote in line for line in source_lines.get(sid, []))):
                raise ValueError("unverified_prompt_citation")
            if source_prompts[sid].count(before) != 1:
                raise ValueError("prompt_passage_not_supported_by_source")
            exact.append({"session_id": sid, "quote": quote})
        if len({item["session_id"] for item in exact}) < 2:
            raise ValueError("insufficient_independent_prompt_evidence")
        checked.append({"before": before, "after": after, "reason": reason[:600], "evidence": exact})
    return {"summary": proposal["summary"][:600], "edits": checked}


def apply_prompt_edits(text, edits):
    """Apply only to original offsets, so a replacement cannot change a later anchor."""
    patches = []
    for edit in edits:
        before, after = edit["before"], edit["after"]
        start = text.find(before)
        if not before.strip() or start < 0 or start != text.rfind(before):
            raise ValueError("invalid_prompt_anchor")
        patches.append((start, start + len(before), after))
    right = len(text)
    for start, end, after in sorted(patches, reverse=True):
        if end > right:
            raise ValueError("overlapping_prompt_edits")
        text = text[:start] + after + text[end:]
        right = start
    if not text.strip():
        raise ValueError("empty_revised_prompt")
    return text


async def handle_prompt(task, services):
    from team_skills.evolution.model import model_for

    tenant, ident = task.tenant_id, task.subject_id
    repo = MARepository(services.tx)
    async with services.tx.tenant_tx(tenant) as conn:
        await services.tasks.require_current(conn, task)
        operation = await repo.operation(conn, task.payload_ref)
        if not operation or operation["kind"] != KIND or operation["connection_id"] != ident:
            return HandlerResult.fail("ma_payload_mismatch")
        payload = operation["input"]
        if digest(payload) != task.payload_hash:
            return HandlerResult.fail("ma_payload_mismatch")
        if operation["result"] is not None:
            return HandlerResult.succeed(task.task_id)
        connection = await repo.connection(conn, ident)
        if (not connection or not connection["enabled"] or connection["revision"] != payload["revision"]
                or connection["config_hash"] != payload["config_hash"]):
            return HandlerResult.cancelled()
        mode = payload["request"].get("mode", "evolve")
        templates = payload.get("prompt_snapshot", {})
        fixed = operation["checkpoint"]
        sources = fixed.get("sources", payload["request"].get("sources"))
        if mode == "normalize":
            sources = []
        elif sources is None:
            sources = await evidence_sources(conn, repo, ident)
        agent_id = connection["config"]["entry_agent_id"]
    try:
        async with client_for(services, tenant, connection) as client:
            agent = await client.request("GET", f"agents/{agent_id}",
                                         params={"version": fixed["version"]} if fixed.get("version") else {})
        baseline = agent_prompt(agent_id, agent)
        if fixed.get("version") and (not baseline or baseline["version"] != fixed["version"]
                                     or baseline["sha256"] != fixed["sha256"]):
            return HandlerResult.fail("ma_prompt_baseline_changed")
        if not fixed:
            fixed = {"sources": sources, "version": (baseline or {}).get("version"),
                     "sha256": (baseline or {}).get("sha256")}
            async with services.tx.tenant_tx(tenant) as conn:
                await services.tasks.require_current(conn, task)
                await repo.checkpoint(conn, task.task_id, fixed)
        cases = await evidence_for(services.extras["session_payloads"], sources, ident, baseline) if baseline else []
        result = {"agent_id": agent_id, "mode": mode, "base_version": fixed["version"], "base_sha256": fixed["sha256"],
                  "sources": [{k: case[k] for k in ("session_id", "agent_version", "prompt_sha256")}
                              for case in cases]}
        if not baseline or not baseline["system"].strip():
            result.update(status="no_baseline")
        elif mode == "evolve" and len(cases) < 2:
            result.update(status="insufficient_evidence")
        else:
            factory = services.extras.get("ma_prompt_model")
            llm = await (factory(tenant) if factory else model_for(services, tenant))
            prompt_input = {
                "agent": baseline,
                "sessions": [{k: v for k, v in case.items() if k != "effective_system"} for case in cases],
                "historical_prompts_by_sha256": {case["prompt_sha256"]: case["effective_system"] for case in cases
                                                 if case["prompt_sha256"] != baseline["sha256"]},
            }
            with private_trace_content():
                # The configured Ark DeepSeek V4 default can spend most of the
                # worker budget thinking. This bounded edit task needs a short JSON answer.
                options = ({"extra_body": {"thinking": {"type": "disabled"}}}
                           if str(getattr(llm, "model", "")).startswith("deepseek-v4-") else {})
                response = await llm.chat(
                    [{"role": "system", "content": (
                        templates.get("ma_prompt_normalize", {}).get("text", SYSTEM_PROMPT_NORMALIZATION)
                        if mode == "normalize" else
                        templates.get("ma_prompt_evolve", {}).get("text", SYSTEM_PROMPT_EVOLUTION))},
                     {"role": "user", "content": canonical(prompt_input)}],
                    response_format={"type": "json_object"}, max_tokens=6000,
                    trace_name="ma.prompt.evolution", **options,
                )
            proposal = validate_proposal(baseline["system"], cases, json.loads(response), mode=mode)
            if proposal["edits"]:
                revised = apply_prompt_edits(baseline["system"], proposal["edits"])
                if mode == "normalize":
                    with private_trace_content():
                        review = json.loads(await llm.chat(
                            [{"role": "system", "content": templates.get("ma_prompt_review", {}).get(
                                "text", SYSTEM_PROMPT_NORMALIZATION_REVIEW)},
                             {"role": "user", "content": canonical({"before": baseline["system"], "after": revised})}],
                            response_format={"type": "json_object"}, max_tokens=1200,
                            trace_name="ma.prompt.normalization_review", **options,
                        ))
                    reason = review.get("reason")
                    if not isinstance(reason, str) or type(review.get("accepted")) is not bool:
                        raise ValueError("invalid_normalization_review")
                    if not review["accepted"]:
                        proposal = {"summary": "规范化未通过等义检查：" + reason[:450], "edits": []}
                        result["review"] = "normalization_rejected"
                    else:
                        result["review"] = "normalization_equivalent"
                if proposal["edits"]:
                    result["candidate_sha256"] = digest(revised)
            status = ("candidate" if proposal["edits"]
                      else "normalization_rejected" if result.get("review") == "normalization_rejected"
                      else "no_change")
            result.update(proposal, status=status)
        async with services.tx.tenant_tx(tenant) as conn:
            await services.tasks.require_current(conn, task)
            connection = await repo.connection(conn, ident)
            if not connection or not connection["enabled"] or connection["revision"] != payload["revision"]:
                return HandlerResult.cancelled()
            await repo.checkpoint(conn, task.task_id, fixed, result)
        return HandlerResult.succeed(task.task_id)
    except MAError as exc:
        if exc.status == 429 or exc.status >= 500:
            return HandlerResult.retry("ma_prompt_readback_unavailable")
        return HandlerResult.fail("ma_prompt_readback_rejected")
    except TimeoutError:
        return HandlerResult.retry("ma_prompt_model_timeout")
    except APIStatusError as exc:
        return HandlerResult.retry(f"ma_prompt_model_http_{exc.status_code}")
    except (ValueError, TypeError):
        return HandlerResult.retry("ma_prompt_invalid_evidence_or_proposal")
    except TaskAttemptStopped:
        raise
    except Exception:
        # Model/transport errors can contain request or response bodies.
        return HandlerResult.retry("ma_prompt_generation_failed")

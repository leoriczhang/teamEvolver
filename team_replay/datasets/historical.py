"""Build a self-contained Case from one frozen MA Session."""
from __future__ import annotations

import copy
import json
from urllib.parse import urlsplit

from teamEvolver.prompt_runtime import selected as selected_prompt
from teamEvolver.prompts.replay.templates import (
    CANDIDATE_SOURCE_CHECKLIST_ADDENDUM,
    HISTORICAL_CHECKLIST_SEPARATION_SYSTEM,
    HISTORICAL_CHECKLIST_SYSTEM,
)

from .._util import stable_hash
from .delivery_admission import assistant_reply
from .historical_inputs import archived_user_text, first_request, has_feishu_images
from .historical_inputs import links as _links
from .materials import collect_session_materials
from .office_inputs import document_key
from .public_inputs import verify_public_inputs
from .schema import CHECK_EVIDENCE_MODES
from .session_snapshot import snapshot_case


def is_historical(case):
    return (case.get("provenance") or {}).get("baseline_mode") == "original_session"


class HistoricalSourceExcluded(ValueError):
    """An original Session lacks inputs for a self-contained Case."""


def has_input_materials(source):
    missing = (source.get("runtime") or {}).get("materials_missing") or []
    return bool(source.get("source_materials")
                or any(not isinstance(item, dict) or item.get("resource_type") != "tos" for item in missing)
                or any(turn.get("attachments") or has_feishu_images(turn.get("prompt_text") or "")
                       for turn in source.get("turns") or [] if isinstance(turn, dict))
                or collect_session_materials([source]))


async def historical_case(llm, source, skill_name, *, case_id="", methodology_id="", public_input_evidence=(),
                          materials=(), candidate_change=None):
    if has_input_materials(source) and not materials:
        raise HistoricalSourceExcluded("requires_materials")
    case = snapshot_case(source, source)
    shared_storage = any(item.get("resource_type") == "tos"
                         for item in (source.get("runtime") or {}).get("materials_missing") or []
                         if isinstance(item, dict))
    turns = {}
    for number, turn in enumerate(source.get("turns") or [], 1):
        if not isinstance(turn, dict):
            continue
        if (turn.get("prompt_role") or turn.get("prompt_origin")) in {"system", "developer", "tool", "assistant"}:
            continue
        user, assistant = archived_user_text(turn), assistant_reply(turn)
        if materials:
            user = first_request(user)
        turns[number] = {"user": user[:12000], "assistant": assistant[-16000:]}
    if not any(t["user"].strip() for t in turns.values()):
        raise HistoricalSourceExcluded("no_self_contained_task")
    original_links = set().union(*(_links(turn["user"]) for turn in turns.values()))
    verified = [entry for entry in public_input_evidence
                if entry.get("verified_anonymous") is True and entry.get("url") in original_links]
    verified.extend(await verify_public_inputs(original_links - {x["url"] for x in verified}))
    public_proof = {x["url"]: x for x in verified}
    material_by_document = {tuple(m["source_document"]): m for m in materials if m.get("source_document")}
    protected_documents = sorted(url for url in original_links if url not in public_proof
                                 and document_key(url) and document_key(url) not in material_by_document)
    host = urlsplit(getattr(llm, "base_url", "") or "").hostname or ""
    # This stage extracts a compact task and its citations. On Ark, default
    # reasoning can exhaust the deadline before writing the JSON response.
    options = {"extra_body": {"thinking": {"type": "disabled"}}} if host.endswith(".volces.com") else {}
    raw = await llm.chat(
        [{"role": "system", "content": selected_prompt("historical_checklist", HISTORICAL_CHECKLIST_SYSTEM) +
          ("\n\n" + CANDIDATE_SOURCE_CHECKLIST_ADDENDUM if candidate_change is not None else "")},
         {"role": "user", "content": json.dumps({
             "turns": turns, "public_input_evidence": verified, "has_shared_storage_mount": shared_storage,
             "verified_user_materials": [
                 {"path": m["path"], "turn": m.get("source_turn", 1),
                  **({"urls": sorted(url for url in original_links
                                     if document_key(url) == tuple(m["source_document"]))}
                     if m.get("source_document") else {})}
                 for m in materials
             ],
             "unverified_office_document_urls": protected_documents,
             **({"candidate_change": candidate_change} if candidate_change is not None else {}),
         }, ensure_ascii=False)}],
        response_format={"type": "json_object"}, max_tokens=4500,
        trace_name="replay.historical_checklist", **options,
    )
    result = json.loads(raw)
    if not isinstance(result, dict):
        raise ValueError("Invalid original Session synthesis")
    if result.get("excluded") in ("requires_materials", "no_self_contained_task"):
        raise HistoricalSourceExcluded(result["excluded"])
    if shared_storage and result.get("requires_shared_storage_inputs") is not False:
        raise HistoricalSourceExcluded("requires_materials")
    query, citations = result.get("query"), result.get("request_sources")
    final_turn = result.get("final_reply_turn")
    if not isinstance(query, str) or not query.strip() or not isinstance(citations, list) or not citations:
        raise ValueError("Original Session task is missing verified user evidence")
    for citation in citations:
        turn, quote = (citation.get("turn"), citation.get("quote")) if isinstance(citation, dict) else (None, None)
        if (type(turn) is not int or not isinstance(quote, str)
                or not quote.strip() or quote not in turns.get(turn, {}).get("user", "")):
            raise ValueError("Original Session task is missing verified user evidence")
    public_urls = result.get("public_input_urls", [])
    proposed_links = _links(query)
    if not isinstance(public_urls, list) or any(
        not isinstance(url, str) or url not in proposed_links or url not in original_links
        for url in public_urls
    ):
        raise ValueError("Public material URL must be preserved from the original user request")
    if protected_documents:
        references = result.get("reference_only_urls")
        if not isinstance(references, list) or any(url not in references for url in protected_documents):
            raise HistoricalSourceExcluded("requires_materials")
    if (type(final_turn) is not int or final_turn < max(row["turn"] for row in citations)
            or not turns.get(final_turn, {}).get("assistant", "").strip()):
        raise ValueError("Original Session final reply is missing")
    rows = result.get("checks")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 20:
        raise ValueError("Original Session Checklist is missing or too large")
    checks, evidence = [], {}
    allowed_changes = set((candidate_change or {}).get("notes") or {})
    allowed_changes.update(
        item["path"] for item in ((candidate_change or {}).get("proposal") or {}).get("files") or []
        if isinstance(item, dict) and item.get("path")
    )
    coverage = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid original Session Checklist item")
        turn, role, quote = row.get("turn"), row.get("role"), row.get("quote")
        text, kind = row.get("text"), row.get("kind")
        if (type(turn) is not int or role not in ("user", "assistant") or not isinstance(quote, str)
                or not quote.strip() or quote not in turns.get(turn, {}).get(role, "")
                or (role == "assistant" and turn != final_turn) or turn > final_turn
                or kind != "output" or not isinstance(text, str) or not text.strip()):
            raise ValueError("Original Session Checklist item is missing verified source evidence")
        check_id = f"H{len(checks) + 1:02d}"
        mode, scope, path = row.get("evidence_mode"), row.get("coverage"), row.get("change_path")
        if not isinstance(mode, str) or mode not in CHECK_EVIDENCE_MODES:
            raise ValueError("Checklist item needs a supported evidence mode")
        citation = {"turn": turn, "role": role, "quote": quote}
        if candidate_change is not None:
            if scope not in ("user_requirement", "candidate_change", "both"):
                raise ValueError("Checklist item needs a coverage category")
            if scope in {"user_requirement", "both"}:
                if role != "user":
                    raise ValueError("Checklist must quote the user's original requirement")
                coverage.add("user")
            if scope in {"candidate_change", "both"}:
                if not isinstance(path, str) or path not in allowed_changes:
                    raise ValueError("Checklist change is outside the frozen candidate's diff")
                coverage.add("change")
                citation["change_path"] = path
            citation["coverage"] = scope
        checks.append({"id": check_id, "kind": kind, "text": text.strip(), "evidence_mode": mode})
        evidence[check_id] = citation
    if candidate_change is not None and coverage != {"user", "change"}:
        raise HistoricalSourceExcluded("source_checklist_coverage_missing")
    first, required_inputs = None, []
    if candidate_change is not None or materials:
        cited_turns = {citation["turn"] for citation in citations}
        first = result.get("first_task_turn", min(cited_turns))
        if type(first) is not int or first not in cited_turns:
            raise ValueError("Replay task needs a quote from the first real request")
        original_request = turns[first]["user"]
        first_links = _links(original_request)
        if not original_request or all(part in first_links for part in original_request.split()):
            raise HistoricalSourceExcluded("no_self_contained_task")
        if any(m.get("source_turn", 1) > first for m in materials):
            raise HistoricalSourceExcluded("material_arrived_after_task")
        query = original_request
        required_inputs = result.get("required_input_sources", []) if candidate_change is not None else []
        if not isinstance(required_inputs, list) or len(required_inputs) > 8:
            raise ValueError("Invalid required task inputs")
        for item in required_inputs:
            number, quote = (item.get("turn"), item.get("quote")) if isinstance(item, dict) else (None, None)
            if (type(number) is not int or not first < number <= final_turn or not isinstance(quote, str)
                    or not quote.strip() or quote not in turns.get(number, {}).get("user", "")):
                raise ValueError("Required task input is missing an exact original quotation")
            if materials:
                raise HistoricalSourceExcluded("material_arrived_after_task")
        for item in sorted(required_inputs, key=lambda row: row["turn"]):
            if item["quote"] not in query:
                query += "\n" + item["quote"]
        for url in sorted(set(public_urls) - _links(query)):
            if url not in public_proof or not any(url in _links(turn["user"]) for number, turn in turns.items()
                                                  if number < first):
                raise HistoricalSourceExcluded("requires_materials")
            query += f"\n{url}"
    else:
        separation = json.loads(await llm.chat(
            [{"role": "system", "content": selected_prompt(
                "historical_separation", HISTORICAL_CHECKLIST_SEPARATION_SYSTEM)},
             {"role": "user", "content": json.dumps({"query": query, "checks": checks}, ensure_ascii=False)}],
            response_format={"type": "json_object",}, max_tokens=1500,
            trace_name="replay.historical_checklist_separation", **options,
        ))
        if not isinstance(separation, dict) or separation.get("leaked_check_ids") != []:
            raise ValueError("Original Session Query repeats or discloses hidden Checklist criteria")
    query_links = _links(query)
    if query_links.intersection(protected_documents):
        raise HistoricalSourceExcluded("requires_materials")
    for url in sorted(query_links, key=len, reverse=True):
        if material := material_by_document.get(document_key(url)):
            query = query.replace(url, material["path"].removeprefix("uploads/"))
    public_urls = sorted((set(public_urls) | public_proof.keys()) & _links(query))
    sid = case["provenance"]["session_id"]
    case.update(case_id=case_id or "original-" + stable_hash([sid, skill_name, methodology_id])[:32],
                query=query.strip(), skill_ids=[skill_name], checks=checks)
    case["replay"]["progressive_disclosure"]["enabled"] = True
    case["metadata"]["name"] = str(source.get("title") or query).strip()[:100]
    case["provenance"].update(
        synthesis_mode="original_session", checklist_sources=evidence,
        request_sources=citations, final_reply_turn=final_turn, evaluation_scope="final_delivery",
        **({"public_input_urls": public_urls} if public_urls else {}),
        **({"public_input_evidence": [public_proof[url] for url in public_urls if url in public_proof]}
           if public_proof else {}),
        **({"baseline_mode": "original_session"} if (source.get("runtime") or {}).get("type") == "managed-agents"
           else {}),
        native_session_id=(source.get("runtime_context") or {}).get("source_session_id") or sid,
        **({"methodology_id": methodology_id} if methodology_id else {}),
    )
    if first is not None:
        case["provenance"]["turn_num"] = first
        if required_inputs:
            case["provenance"]["required_input_sources"] = required_inputs
    if shared_storage:
        case["provenance"]["source_runtime"]["materials_missing"] = []
        case["provenance"]["input_recovery"] = {
            "kind": "isolated_scratch_storage", "shares_original_working_directory": False,
        }
    if materials:
        case["materials"] = list(materials)
        case["provenance"]["source_runtime"]["materials_missing"] = []
        case["provenance"]["input_recovery"] = {
            "kind": "verified_attachments", "shares_original_working_directory": False,
            "materials": [{k: v for k, v in m.items() if k != "content_b64"} for m in materials],
        }
    # Judge sees the frozen trace; only the ordinary user prompt reaches MA.
    case["provenance"]["session_snapshot"] = copy.deepcopy(source)
    return case

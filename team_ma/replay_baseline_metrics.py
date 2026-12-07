"""Freeze original-session usage at the same MA turn as the replay baseline."""

import json
import re

from session_ingestion.queries import SessionQueries
from team_replay.datasets.delivery_admission import assistant_reply
from team_replay.datasets.historical_inputs import first_request
from teamEvolver.managed_agents.events import complete, metrics, turns
from teamEvolver.storage.postgres import PostgresObjectStore

FIELDS = ("total_tokens", "tool_call_count")
ROUTING_MENTION = re.compile(r"^@[\w.-]+[ \t]+")


def _projection(values, *, boundary="", unavailable="original_event_range_unverified"):
    values = {key: values[key] for key in FIELDS if type(values.get(key)) is int and values[key] >= 0}
    return {
        "values": values, "end_event_id": boundary,
        "missing": {key: "original_model_usage_incomplete" if boundary and key == "total_tokens" else unavailable
                    for key in FIELDS if key not in values},
    }


def _same_scope(source, session_id, native_id, connection_id):
    context = source.get("runtime_context") or {}
    runtime = source.get("runtime") or {}
    return (source.get("session_id") == session_id and context.get("source_session_id") == native_id
            and runtime.get("connection_id") == connection_id)


def _event_range(events, frozen, final_turn, archive_end):
    """Match the frozen dialogue, then count only through its verified MA end event."""
    events = complete(events)
    archive_end_index = next((i for i, event in enumerate(events) if event["id"] == archive_end), None)
    if archive_end_index is None or not 1 <= final_turn <= len(frozen):
        return None
    events = events[:archive_end_index + 1]
    starts = [i for i, event in enumerate(events)
              if event.get("type") == "user.message" and not event.get("session_thread_id")]
    if len(starts) < final_turn:
        return None
    stop = starts[final_turn] if len(starts) > final_turn else len(events)
    # MA may emit the next round's running event before its user.message.
    # Its arrival cannot move this delivery's cutoff past the previous idle.
    end = next((event for event in reversed(events[starts[final_turn - 1]:stop])
                if event.get("type") == "session.status_idle" and not event.get("session_thread_id")
                and event.get("stop_reason", {}).get("type") == "end_turn"), None)
    if end is None:
        return None
    stop = next(i for i in range(starts[final_turn - 1], stop) if events[i]["id"] == end["id"]) + 1
    scoped = events[:stop]
    original = turns(scoped)
    if len(original) != final_turn:
        return None
    for index, (pinned, actual) in enumerate(zip(frozen[:final_turn], original)):
        if not isinstance(pinned, dict):
            return None
        prompt = str(pinned.get("prompt_text") or "").strip()
        before = actual["prompt_text"].strip()
        if prompt != before:
            clean = first_request(before)
            # Older hand-authored image cases also stripped the routing mention.
            if index != 0 or not prompt or not (
                prompt == clean or (clean != before and prompt == ROUTING_MENTION.sub("", clean)
                                    and assistant_reply(pinned).strip() == assistant_reply(actual).strip())
            ):
                return None
        if pinned.get("trace_id") and pinned["trace_id"] != actual["trace_id"]:
            return None
    pinned_reply = assistant_reply(frozen[final_turn - 1]).strip()
    if not pinned_reply or pinned_reply != assistant_reply(original[-1]).strip():
        return None
    return scoped, end["id"]


async def freeze_baseline_metrics(tx, tenant_id, provenance, connection_id):
    source = provenance.get("session_snapshot") or {}
    frozen = source.get("turns") or []
    final_turn = provenance.get("final_reply_turn", len(frozen))
    session_id, native_id = provenance.get("session_id"), provenance.get("native_session_id")
    if not (session_id and native_id and connection_id and type(final_turn) is int and 1 <= final_turn <= len(frozen)):
        return _projection({})
    # A full native snapshot already carries usage tied to its archived event boundary.
    meta = source.get("meta") or {}
    pinned_end = meta.get("ma_end_event_id")
    pinned = _projection(source.get("metrics") or {}, boundary=pinned_end or "")
    same_archive = (
        pinned_end and final_turn == len(frozen) and isinstance(frozen[-1], dict)
        and pinned_end in (frozen[-1].get("event_ids") or [])
        and _same_scope(source, session_id, native_id, connection_id)
    )
    if same_archive and not pinned["missing"]:
        return pinned
    try:
        async with tx.tenant_tx(tenant_id) as conn:
            row = await SessionQueries(tx).get_session(conn, session_id=session_id)
            if not row or not row["content_ref"]:
                return pinned if same_archive else _projection({}, unavailable="original_archive_unavailable")
            store = PostgresObjectStore(tx, tenant_id)
            archive = json.loads(await store.get(conn, row["content_ref"]))
            archive = archive.get("session", archive)
            if not _same_scope(archive, session_id, native_id, connection_id):
                return pinned if same_archive else _projection({})
            archive_meta = archive.get("meta") or {}
            event_ref = (archive_meta.get("raw_events") or {}).get("object_ref")
            archive_end = archive_meta.get("ma_end_event_id")
            if not event_ref or not archive_end:
                return pinned if same_archive else _projection({}, unavailable="original_archive_unavailable")
            events = json.loads(await store.get(conn, event_ref))
    except (FileNotFoundError, ValueError, TypeError, AttributeError):
        return pinned if same_archive else _projection({}, unavailable="original_archive_unavailable")
    if not isinstance(events, list) or not all(isinstance(event, dict) for event in events):
        return pinned if same_archive else _projection({}, unavailable="original_archive_unavailable")
    match = _event_range(events, frozen, final_turn, archive_end)
    if not match:
        return pinned if same_archive else _projection({})
    events, boundary = match
    return _projection(metrics(events), boundary=boundary)

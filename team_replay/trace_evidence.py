"""Extract source-verified quotations from long traces; never truncate silently."""
from __future__ import annotations

import hashlib
import json
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context

from teamEvolver.prompt_runtime import selected
from teamEvolver.prompts.replay.templates import (
    EXTRACT_SYSTEM,
)

MAX_TRACE_CHARS = 60000
MAX_CHUNKS = 128
MAX_JUDGE_CHARS = 300000
SEGMENT_CHARS = 500
MAX_VERIFIED_SELECTIONS = 12
EXTRACT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["selections"],
    "properties": {"selections": {
        "type": "array", "maxItems": 6, "items": {
            "type": "object", "additionalProperties": False,
            "required": ["requirement_id", "segment_id"],
            "properties": {"requirement_id": {"type": "string"},
                           "segment_id": {"type": "integer", "minimum": 0}},
        },
    }},
}


class InvalidTraceSelection(ValueError):
    """The returned evidence selections cannot be matched to the source."""


class TraceCapacityExceeded(ValueError):
    """The locally prepared evidence exceeds the configured bounds."""


def prepare_judge_payload(payload, harness, completion):
    """Keep artifacts visual; compact only messages, with every character read."""
    source = json.dumps(payload["messages"], ensure_ascii=False)
    if len(source) <= MAX_TRACE_CHARS:
        result = payload
    else:
        parts = [source[offset:offset + MAX_TRACE_CHARS] for offset in range(0, len(source), MAX_TRACE_CHARS)]
        if len(parts) > MAX_CHUNKS:
            raise TraceCapacityExceeded("Replay trace exceeds bounded evidence extraction capacity")
        expected = {item["id"] for item in payload["checklist"]}
        starts, offset = [], 1
        for message in payload["messages"]:
            starts.append(offset)
            offset += len(json.dumps(message, ensure_ascii=False)) + 2

        def origins(start, end):
            first = max(0, bisect_right(starts, start) - 1)
            last = max(first, bisect_right(starts, end - 1) - 1)
            return [{"message_index": n, **{k: payload["messages"][n][k]
                     for k in ("role", "event_id", "tool_name", "has_error", "session_thread_id")
                     if k in payload["messages"][n]}}
                    for n in range(first, last + 1)]

        system = selected("replay_extract", EXTRACT_SYSTEM)

        def extract(item):
            index, text = item
            segments = [{"segment_id": n, "text": text[offset:offset + SEGMENT_CHARS],
                         "origins": origins(index * MAX_TRACE_CHARS + offset,
                                            index * MAX_TRACE_CHARS + min(offset + SEGMENT_CHARS, len(text)))}
                        for n, offset in enumerate(range(0, len(text), SEGMENT_CHARS))]
            def verify(raw):
                quotes = raw.get("selections")
                if not isinstance(quotes, list):
                    raise InvalidTraceSelection("Invalid trace evidence selections")
                verified = {}
                for quote in quotes:
                    if (not isinstance(quote, dict) or not isinstance(quote.get("requirement_id"), str)
                            or quote["requirement_id"] not in expected
                            or type(quote.get("segment_id")) is not int
                            or not 0 <= quote["segment_id"] < len(segments)):
                        raise InvalidTraceSelection("Trace evidence selection is not verifiable in source")
                    requirement_id, segment_id = quote["requirement_id"], quote["segment_id"]
                    verified[requirement_id, segment_id] = {
                        "requirement_id": requirement_id, "quote": segments[segment_id]["text"],
                        "source_char_offset": index * MAX_TRACE_CHARS + segment_id * SEGMENT_CHARS,
                        "origins": segments[segment_id]["origins"],
                    }
                # JSON mode does not enforce maxItems. Keep modest overflow
                # only when every quotation maps to the exact source.
                if len(verified) > MAX_VERIFIED_SELECTIONS:
                    raise InvalidTraceSelection("Too many distinct trace evidence selections")
                return list(verified.values())

            request = {"checklist": payload["checklist"], "segments": segments, "chunk_index": index}
            try:
                verified = verify(completion(
                    harness=harness, system=system, schema=EXTRACT_SCHEMA, temperature=0, payload=request,
                ))
            except ValueError:
                verified = verify(completion(
                    harness=harness, schema=EXTRACT_SCHEMA, temperature=0, payload=request,
                    system=system + "\n上次响应不符合格式。重试时最多选6条，每条引用本段中"
                                            "确实存在的 segment_id 和清单里的 requirement_id。",
                ))
            return {"chunk_index": index, "sha256": hashlib.sha256(text.encode()).hexdigest(), "quotes": verified}

        with ThreadPoolExecutor(max_workers=len(parts), thread_name_prefix="replay-evidence") as executor:
            futures = [executor.submit(copy_context().run, extract, item) for item in enumerate(parts)]
            chunks = [future.result() for future in futures]
        result = {**payload, "messages": {
            "representation": "source_verified_quotes", "source_chars": len(source),
            "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
            "all_chunks_read": True, "chunks": chunks,
            "limitations": "LLM-selected quotations, not the complete trace; absence is not proof. "
                          "Agent claims are not artifact verification. Original messages remain archived.",
        }}
    chars = len(json.dumps(result, ensure_ascii=False))
    if chars > MAX_JUDGE_CHARS:
        raise TraceCapacityExceeded(f"Replay judge evidence exceeds text context budget ({chars} > {MAX_JUDGE_CHARS}); "
                                    "no evidence silently omitted")
    return result

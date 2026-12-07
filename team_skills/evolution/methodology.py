"""Extract and corroborate task procedures before proposing Skill changes."""
from __future__ import annotations

import asyncio
import json
from collections import Counter

from team_skills.evolution.agent.contract import extract_json_object
from team_skills.evolution.session_processing import evidence_user, independent_session_id
from teamEvolver.prompts.skills.methodology import CLUSTER, EXTRACT, format_retry

MAX_SIGNALS_PER_TURN = 12


BATCH_SIZE = 8


def user_turns(session):
    """Preserve all main-session user turns; never treat child prompts as user evidence."""
    if "_sop_turns" in session:
        return session["_sop_turns"]
    return [
        {"turn": index, "text": str(turn.get("prompt_text") or "").strip()[:4000]}
        for index, turn in enumerate(session.get("turns") or [], 1)
        if isinstance(turn, dict) and isinstance(turn.get("prompt_text"), str) and turn["prompt_text"].strip()
    ]


class MethodologyOutputError(ValueError):
    """The model did not satisfy the requested evidence response shape."""


async def _ask(llm, system, payload, key, *, timeout_seconds=240, max_tokens=8192, chat_options=None):
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]
    for attempt in range(2):
        raw = await llm.chat(
            messages, response_format={"type": "json_object"}, max_tokens=max_tokens,
            total_timeout_seconds=timeout_seconds, trace_name=f"skill.evolution.methodology.{key}",
            **(chat_options or {}),
        )
        try:
            decoded = json.loads(extract_json_object(raw) or "{}")
        except json.JSONDecodeError:
            decoded = {}
        rows = decoded.get(key) if isinstance(decoded, dict) else None
        if isinstance(rows, list) and all(isinstance(row, dict) for row in rows):
            return rows
        if not attempt:
            # Resend the same evidence. Do not echo the malformed model output.
            messages = [*messages, {
                "role": "user",
                "content": (
format_retry(key)
                ),
            }]
    raise MethodologyOutputError(f"Methodology model did not return a valid {key} array after one format retry")


def _text(row, key, limit=500):
    value = row.get(key)
    return value.strip()[:limit] if isinstance(value, str) else ""


async def _extract(llm, sources):
    turns = {sid: {r["turn"]: r["text"] for r in user_turns(s)} for sid, s in sources.items()}
    result, seen = {sid: [] for sid in sources}, set()
    per_turn = Counter()
    rows = [(sid, turn, text) for sid, index in turns.items() for turn, text in index.items()]
    # Bound prompts by actual characters even for very long conversations.
    batch, chars = [], 0
    batches = []
    for sid, turn, text in rows:
        if batch and (len(batch) >= BATCH_SIZE or chars + len(text) > 8500):
            batches.append(batch)
            batch, chars = [], 0
        batch.append({"session_id": sid, "turn": turn, "text": text,
                      "main_task_summary": str(sources[sid].get("_summary") or "")[:300]})
        chars += len(text)
    if batch:
        batches.append(batch)
    for batch in batches:
        available = {(r["session_id"], r["turn"]) for r in batch}
        for row in await _ask(llm, EXTRACT, {"user_turns": batch}, "signals"):
            sid, turn = _text(row, "session_id", 220), row.get("turn")
            quote, signal, kind = (_text(row, key) for key in ("quote", "signal", "kind"))
            if (type(turn) is not int or (sid, turn) not in available or not quote or not signal
                    or quote not in turns[sid][turn] or kind not in {"requirement", "correction", "acceptance"}):
                continue
            key = (sid, turn, quote, " ".join(signal.casefold().split()))
            if key in seen or per_turn[(sid, turn)] >= MAX_SIGNALS_PER_TURN:
                continue
            seen.add(key)
            per_turn[(sid, turn)] += 1
            result[sid].append({"session_id": sid, "turn": turn, "quote": quote, "signal": signal, "kind": kind})
    return result


class TurnSignalCache:
    """Overlapping Skill groups share one extraction per immutable Session."""
    def __init__(self):
        self.lock = asyncio.Lock()
        self.signals = {}

    async def get(self, llm, sources):
        async with self.lock:
            uncached = {sid: s for sid, s in sources.items() if sid not in self.signals}
            if uncached:
                self.signals.update(await _extract(llm, uncached))
            return [signal for sid in sources for signal in self.signals[sid]]


async def discover(llm, *, name, sessions, min_sessions, min_users, signal_cache=None):
    sources = {s["session_id"]: s for s in sessions if user_turns(s)}
    if len({independent_session_id(s) for s in sources.values()}) < 2:
        return []
    extracted = await (signal_cache or TurnSignalCache()).get(llm, sources)
    signals = {f"s{i}": {**row, "signal_id": f"s{i}"} for i, row in enumerate(extracted, 1)}
    if len({independent_session_id(sources[r["session_id"]]) for r in signals.values()}) < 2:
        return []
    index = [{**r, "quote": r["quote"][:320], "signal": r["signal"][:240],
              "parent": independent_session_id(sources[r["session_id"]]),
              "has_replay_source": bool(sources[r["session_id"]].get("turns"))}
             for r in signals.values()]
    proposed = await _ask(llm, CLUSTER, {"skill": name, "signals": index}, "methods")
    methods = []
    for row in proposed:
        identifiers = row.get("signal_ids")
        if not isinstance(identifiers, list):
            continue
        evidence = [signals[i] for i in dict.fromkeys(i for i in identifiers if isinstance(i, str) and i in signals)]
        relevant = [sources[r["session_id"]] for r in evidence]
        parents = {independent_session_id(s) for s in relevant}
        users = {user for s in relevant if (user := evidence_user(s.get("user_alias"), s))}
        fields = {key: _text(row, key) for key in ("when", "procedure", "acceptance")}
        if (len(parents) < max(2, min_sessions) or not all(fields.values())
                or not any(s.get("turns") for s in relevant)):
            continue
        if len(users) >= max(2, min_users):
            scope = "cross_user"
        elif not users and all(p.startswith("ma:") for p in parents):
            scope = "cross_session_identity_unknown"
        else:
            continue
        methods.append({"methodology_id": f"method-{len(methods) + 1}", **fields,
                        "identity_scope": scope, "evidence": evidence[:16]})
        if len(methods) == 6:
            break
    return methods

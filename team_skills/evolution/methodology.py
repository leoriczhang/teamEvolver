"""Extract and corroborate task procedures before proposing Skill changes."""
from __future__ import annotations

import asyncio
import json
from collections import Counter
from hashlib import sha256

from team_skills.evolution.agent.contract import extract_json_object
from team_skills.evolution.session_processing import evidence_user, independent_session_id
from teamEvolver.config import DEFAULT_LLM_MAX_TOKENS
from teamEvolver.llm import ChatReceipt
from teamEvolver.observability.task_logs import record_task_log
from teamEvolver.prompt_runtime import selected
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


class MethodologyOutputTruncated(MethodologyOutputError):
    """The response hit the provider's output budget."""


def _read_rows(raw, key):
    if not raw.strip():
        return None, "empty_response", None
    try:
        decoded = json.loads(raw)
    except json.JSONDecodeError as exc:
        extracted = extract_json_object(raw)
        if not extracted:
            return None, "invalid_json", exc.pos
        try:
            decoded = json.loads(extracted)
        except json.JSONDecodeError as inner:
            return None, "invalid_json", raw.index(extracted) + inner.pos
    if not isinstance(decoded, dict) or key not in decoded:
        return None, "missing_array", None
    rows = decoded[key]
    if not isinstance(rows, list):
        return None, "invalid_array_type", None
    if not all(isinstance(row, dict) for row in rows):
        return None, "invalid_array_item", None
    return rows, None, None


async def _ask(llm, system, payload, key, *, max_tokens=None, chat_options=None, batch=None):
    options = dict(chat_options or {})
    budget = getattr(llm, "max_tokens", None)
    options.setdefault("max_tokens", max_tokens or (budget if type(budget) is int and budget > 0
                                                    else DEFAULT_LLM_MAX_TOKENS))
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
    ]
    for attempt in range(2):
        stage = f"skill.evolution.methodology.{key}"
        receipt = ChatReceipt()
        context = {"stage": stage, "expected_key": key, "format_attempt": attempt + 1, **(batch or {})}
        try:
            raw = await llm.chat(
                messages, response_format={"type": "json_object"}, trace_name=stage, receipt=receipt, **options,
            )
        except Exception as exc:
            fields = {**vars(receipt), "request_id": getattr(exc, "request_id", None) or receipt.request_id}
            await record_task_log("model.request_failed", "error", **context, **fields,
                                  error_type=type(exc).__name__, http_status=getattr(exc, "status_code", None))
            raise
        rows, reason, parse_position = _read_rows(raw, key)
        truncated = receipt.finish_reason == "length"
        if reason is None and not truncated:
            return rows
        await record_task_log(
            "model.output_invalid", "error" if attempt else "warning", **context, **vars(receipt),
            reason="output_truncated" if truncated else reason,
            validation_error=reason, output_chars=len(raw), parse_position=parse_position,
        )
        if truncated and batch and batch["batch_size"] > 1:
            raise MethodologyOutputTruncated("Model output reached its limit; retry smaller evidence batches")
        if not attempt:
            # Resend the same evidence. Do not echo the malformed model output.
            messages = [*messages, {"role": "user", "content": format_retry(key)}]
    raise MethodologyOutputError(f"Methodology model did not return a valid {key} array after one format retry")


def _text(row, key, limit=500):
    value = row.get(key)
    return value.strip()[:limit] if isinstance(value, str) else ""


async def _extract_batch(llm, batch):
    available = {(sid, turn): text for sid, turn, text, _ in batch}
    result, seen = {key: [] for key in available}, set()
    per_turn = Counter()
    turns = [{"session_id": sid, "turn": turn, "text": text, "main_task_summary": summary}
             for sid, turn, text, summary in batch]
    batch_id = sha256(json.dumps(list(available)).encode()).hexdigest()[:16]
    try:
        rows = await _ask(llm, selected("method_extract", EXTRACT), {"user_turns": turns}, "signals",
                          batch={"batch_id": batch_id, "batch_size": len(batch)})
    except MethodologyOutputTruncated:
        middle = len(batch) // 2
        return [*await _extract_batch(llm, batch[:middle]), *await _extract_batch(llm, batch[middle:])]
    for row in rows:
        sid, turn = _text(row, "session_id", 220), row.get("turn")
        quote, signal, kind = (_text(row, key) for key in ("quote", "signal", "kind"))
        if (type(turn) is not int or (sid, turn) not in available or not quote or not signal
                or quote not in available[sid, turn] or kind not in {"requirement", "correction", "acceptance"}):
            continue
        key = (sid, turn, quote, " ".join(signal.casefold().split()))
        if key in seen or per_turn[(sid, turn)] >= MAX_SIGNALS_PER_TURN:
            continue
        seen.add(key)
        per_turn[(sid, turn)] += 1
        result[sid, turn].append({"session_id": sid, "turn": turn, "quote": quote, "signal": signal, "kind": kind})
    return [result[sid, turn] for sid, turn, _, _ in batch]


def _batches(rows):
    batch, chars = [], 0
    for row in rows:
        text = row[2]
        if batch and (len(batch) >= BATCH_SIZE or chars + len(text) > 8500):
            yield batch
            batch, chars = [], 0
        batch.append(row)
        chars += len(text)
    if batch:
        yield batch


class TurnSignalCache:
    """Share in-flight turns between groups and retain each successful batch."""
    def __init__(self, checkpoint=None):
        self.checkpoint = checkpoint
        self.signals = {}
        self.inflight = {}

    async def _load(self, llm, batch):
        try:
            if self.checkpoint is None:
                rows = await _extract_batch(llm, batch)
            else:
                rows = await self.checkpoint(batch, lambda missing: _extract_batch(llm, missing),
                                             selected("method_extract", EXTRACT))
            self.signals.update(zip(batch, rows, strict=True))
        finally:
            for row in batch:
                self.inflight.pop(row, None)

    async def get(self, llm, sources):
        rows = list(dict.fromkeys((sid, turn["turn"], turn["text"], str(s.get("_summary") or "")[:300])
                                  for sid, s in sources.items() for turn in user_turns(s)))
        # Claim all missing turns before yielding to any other group.
        for batch in _batches(row for row in rows if row not in self.signals and row not in self.inflight):
            task = asyncio.create_task(self._load(llm, batch))
            task.add_done_callback(lambda done: None if done.cancelled() else done.exception())
            self.inflight.update(dict.fromkeys(batch, task))
        pending = {self.inflight[row] for row in rows if row in self.inflight}
        if pending:
            outcomes = await asyncio.gather(*(asyncio.shield(task) for task in pending), return_exceptions=True)
            for outcome in outcomes:
                if isinstance(outcome, BaseException):
                    raise outcome
        return [signal for row in rows for signal in self.signals[row]]

    async def close(self):
        pending = set(self.inflight.values())
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)


async def discover(llm, *, name, sessions, min_sessions, min_users, signal_cache=None):
    required_sessions = max(2, min_sessions)
    sources = {s["session_id"]: s for s in sessions if user_turns(s)}
    if len({independent_session_id(s) for s in sources.values()}) < required_sessions:
        return []
    if signal_cache is None:
        local = TurnSignalCache()
        try:
            extracted = await local.get(llm, sources)
        finally:
            await local.close()
    else:
        extracted = await signal_cache.get(llm, sources)
    signals = {f"s{i}": {**row, "signal_id": f"s{i}"} for i, row in enumerate(extracted, 1)}
    if len({independent_session_id(sources[r["session_id"]]) for r in signals.values()}) < required_sessions:
        return []
    user_keys = {sid: evidence_user(source.get("user_alias"), source) for sid, source in sources.items()}
    labels = {key: f"user-{i}" for i, key in enumerate(sorted(set(user_keys.values()) - {""}), 1)}
    index = [{**r, "quote": r["quote"][:320], "signal": r["signal"][:240],
              "parent": independent_session_id(sources[r["session_id"]]),
              "user": labels.get(user_keys[r["session_id"]]),
              "has_replay_source": bool(sources[r["session_id"]].get("turns"))}
             for r in signals.values()]
    system = selected("method_cluster", CLUSTER).replace("__METHOD_MIN_SESSIONS__", str(required_sessions)).replace(
        "__MIN_GROUP_USERS__", str(min_users),
    )
    proposed = await _ask(llm, system, {"skill": name, "signals": index}, "methods")
    methods = []
    for row in proposed:
        identifiers = row.get("signal_ids")
        if not isinstance(identifiers, list):
            continue
        evidence = [signals[i] for i in dict.fromkeys(i for i in identifiers if isinstance(i, str) and i in signals)]
        relevant = [sources[r["session_id"]] for r in evidence]
        parents = {independent_session_id(s) for s in relevant}
        users = {user_keys[r["session_id"]] for r in evidence} - {""}
        fields = {key: _text(row, key) for key in ("when", "procedure", "acceptance")}
        if (len(parents) < required_sessions or not all(fields.values())
                or not any(s.get("turns") for s in relevant)):
            continue
        if len(users) >= max(1, min_users):
            scope = "cross_user" if len(users) > 1 else "cross_session_single_user"
        elif not users and all(p.startswith("ma:") for p in parents):
            scope = "cross_session_identity_unknown"
        else:
            continue
        # Keep at least one row per distinct user and Session before trimming
        # repeated signals so higher thresholds remain provable in the plan.
        by_user = {user_keys[r["session_id"]]: r for r in evidence if user_keys[r["session_id"]]}
        by_parent = {independent_session_id(sources[r["session_id"]]): r for r in evidence}
        chosen = {r["signal_id"]: r for r in [*by_user.values(), *by_parent.values()]}
        methods.append({"methodology_id": f"method-{len(methods) + 1}", **fields,
                        "identity_scope": scope, "min_sessions": required_sessions,
                        "min_users": min_users if scope != "cross_session_identity_unknown" else 0,
                        "evidence": list(chosen.values())[:max(16, required_sessions + min_users)]})
        if len(methods) == 6:
            break
    return methods

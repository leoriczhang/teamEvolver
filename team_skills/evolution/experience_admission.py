"""Admit only Sessions with observable user iteration or approval."""
from __future__ import annotations

import logging
import re

from openai import APIError

from team_skills.evolution.experience_evidence import excerpt
from team_skills.evolution.methodology import MethodologyOutputError, _ask, user_turns
from teamEvolver.prompts.experience.distillation import ASSESS_USER_APPROVAL

logger = logging.getLogger(__name__)
ADMISSION_VERSION = "three-user-turns-or-model-approval-v3"
MIN_USER_TURNS = 3
_APPROVAL_BATCH_SIZE = 8
_REMINDER = re.compile(r"<system-reminder\b[^>]*>.*?</system-reminder>", re.I | re.S)
_CONTINUATION = re.compile(
    r"(?:(?:请)?继续(?:吧|执行|完成|上一个任务|之前的任务)?|接着做|"
    r"(?:please )?continue(?: (?:the task|from where you left off))?|"
    r"resume(?: (?:the task|from where you left off))?)[\s.!。！]*", re.I,
)
_AUTO_TEMPLATE = re.compile(
    r"^(?:请继续执行该会话原来的用户需求|继续当前用户原先授权的任务|从当前会话的中断处继续原任务)"
)
_SYNTHETIC = {"system", "developer", "assistant", "tool", "scheduler", "automation",
              "auto_continue", "automatic_continuation"}


def experience_user_inputs(session):
    if "_experience_user_inputs" in session and not session.get("turns"):
        return [row for row in session["_experience_user_inputs"] if not _AUTO_TEMPLATE.match(row["text"])]
    raw = {i: turn for i, turn in enumerate(session.get("turns") or [], 1) if isinstance(turn, dict)}
    result = []
    for row in user_turns(session):
        number = row["turn"]
        original = raw.get(number, {})
        origin = str(original.get("prompt_role") or original.get("prompt_origin") or "").strip().lower()
        if origin in _SYNTHETIC or original.get("is_auto_continuation") is True:
            continue
        text = _REMINDER.sub("", row["text"]).strip()
        if text and not _CONTINUATION.fullmatch(text) and not _AUTO_TEMPLATE.match(text):
            result.append({"turn": number, "text": excerpt(text, 1000),
                           "preceding_response": excerpt(raw.get(number - 1, {}).get("response_text"), 380)})
    return result


async def admitted_sessions(llm, sessions):
    """Admit by turn count or model-identified user approval."""
    sessions = {session["session_id"]: session for session in sessions}
    admitted, pending = set(), []
    for sid, session in sessions.items():
        turns = experience_user_inputs(session)
        if len(turns) >= MIN_USER_TURNS:
            admitted.add(sid)
        elif any(turn["turn"] > 1 or turn["preceding_response"] for turn in turns):
            pending.append({"session_id": sid, "turns": turns})

    for start in range(0, len(pending), _APPROVAL_BATCH_SIZE):
        batch = pending[start:start + _APPROVAL_BATCH_SIZE]
        eligible = {
            (row["session_id"], turn["turn"]): turn["text"]
            for row in batch for turn in row["turns"]
            if turn["turn"] > 1 or turn["preceding_response"]
        }
        try:
            approvals = await _ask(llm, ASSESS_USER_APPROVAL, {"sessions": batch}, "approvals", timeout_seconds=20)
        except (APIError, MethodologyOutputError, RuntimeError, TimeoutError) as exc:
            logger.warning("Could not assess user approval for %d short sessions: %s", len(batch), type(exc).__name__)
            continue
        for row in approvals:
            sid, turn, quote = row.get("session_id"), row.get("turn"), row.get("quote")
            if (isinstance(sid, str) and type(turn) is int and isinstance(quote, str)
                    and quote.strip() and quote.strip() in eligible.get((sid, turn), "")):
                admitted.add(sid)
    return {sid: session for sid, session in sessions.items() if sid in admitted}

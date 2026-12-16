"""Admit historical datasets using actual user-facing deliveries."""
from __future__ import annotations

import json

from teamEvolver.prompt_runtime import selected
from teamEvolver.prompts.replay.templates import HISTORICAL_DELIVERY_ADMISSION_SYSTEM

MIN_DELIVERY_ROUNDS = 3


def assistant_reply(turn):
    replies = [
        m["content"] for m in turn.get("messages") or []
        if isinstance(m, dict) and m.get("role") == "assistant"
        and isinstance(m.get("content"), str) and m["content"].strip()
    ]
    return "\n".join(replies) if replies else str(turn.get("response_text") or "")


def delivery_turns(source):
    rows = []
    for index, turn in enumerate(source.get("turns") or [], 1):
        if not isinstance(turn, dict):
            continue
        role = turn.get("prompt_role") or turn.get("prompt_origin")
        if role in {"system", "developer", "tool", "assistant"}:
            continue
        reply = assistant_reply(turn)
        user = "" if turn.get("is_auto_continuation") else str(turn.get("prompt_text") or "")
        if user.strip() or reply.strip():
            rows.append({"turn": index, "user": user[:3000], "assistant": reply[-8500:]})
    return rows


async def admit_delivery_session(llm, source):
    """Return three or more distinct, evidence-backed rounds or no admission."""
    turns = delivery_turns(source)
    if sum(bool(t["user"].strip()) for t in turns) < MIN_DELIVERY_ROUNDS:
        return None
    result = await llm.chat(
        [{"role": "system", "content": selected("historical_admission", HISTORICAL_DELIVERY_ADMISSION_SYSTEM)},
         {"role": "user", "content": json.dumps({"turns": turns}, ensure_ascii=False)}],
        response_format={"type": "json_object"}, max_tokens=2400,
        trace_name="replay.dataset_delivery_admission",
    )
    data = json.loads(result)
    return verified_deliveries(source, data)


def verified_deliveries(source, data):
    """Recheck the archived quotations when consuming a saved admission decision."""
    if not isinstance(data, dict) or data.get("real_task") is not True:
        return None
    deliveries = data.get("deliveries")
    if not isinstance(deliveries, list):
        return None
    by_turn = {row["turn"]: row for row in delivery_turns(source)}
    users, replies, evidence = set(), set(), []
    for item in deliveries:
        if not isinstance(item, dict):
            continue
        user, reply = item.get("user_turn"), item.get("reply_turn")
        quote, output = item.get("quote"), item.get("result")
        if (type(user) is not int or type(reply) is not int or reply < user or user in users or reply in replies
                or not by_turn.get(user, {}).get("user", "").strip()
                or not isinstance(quote, str) or not quote.strip()
                or quote not in by_turn.get(reply, {}).get("assistant", "")
                or not isinstance(output, str) or not output.strip()):
            continue
        users.add(user)
        replies.add(reply)
        evidence.append({"user_turn": user, "reply_turn": reply, "quote": quote, "result": output.strip()})
    if len(evidence) < MIN_DELIVERY_ROUNDS:
        return None
    return {"basis": "archived_user_facing_replies", "real_task": True,
            "verified_rounds": len(evidence), "deliveries": evidence}

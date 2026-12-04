"""Resolve synthetic Case inputs semantically without rewriting its task."""

import json

from teamEvolver.prompts.replay.templates import (
    INPUT_CONTRACT_SYSTEM as SYSTEM,
)

from ._util import stable_hash


async def resolve(client, case):
    payload = {key: case[key] for key in ("query", "checks")}
    response = await client.chat(
        [{"role": "system", "content": SYSTEM},
         {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
        response_format={"type": "json_object"}, max_tokens=2048,
        trace_name="replay.input_contract", total_timeout_seconds=120,
    )
    value = json.loads(response)
    if value.get("mode") not in {"self_contained", "source_materials"}:
        raise ValueError("Invalid Replay input contract")
    if value["mode"] == "self_contained":
        quote = value.get("evidence_quote")
        if not isinstance(quote, str) or not quote.strip() or quote not in case["query"]:
            raise ValueError("Replay input exclusion needs an exact Case quote")
    return {**value, "input_hash": stable_hash(payload), "source": "model"}

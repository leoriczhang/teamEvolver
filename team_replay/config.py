"""Tenant Replay configuration, loaded only from the required PG module row."""

from __future__ import annotations

from dataclasses import dataclass

DEFAULT_REPLAY_CONFIG = {
    "concurrency": 0, "timeout_seconds": 0, "max_interactions": 0,
    "account_id": "default", "llm_model_id": "",
}


@dataclass(frozen=True)
class ReplayConfig:
    revision: int
    config: dict


async def load_replay_config(repo, conn):
    row = await repo.read_tenant_module(conn, "replay")
    forbidden = {"api_key", "token", "password", "llm_api_key"}
    if set(row.config) & forbidden:
        raise ValueError("Replay configuration must use secret refs")
    run_options({key: row.config[key] for key in ("concurrency", "timeout_seconds", "max_interactions")
                 if key in row.config})
    return ReplayConfig(row.revision, {**DEFAULT_REPLAY_CONFIG, **row.config})


def run_options(body, *, defaults=DEFAULT_REPLAY_CONFIG):
    if not isinstance(body, dict):
        raise ValueError("Replay options must be an object")
    if set(body) - {"concurrency", "timeout_seconds", "max_interactions"}:
        raise ValueError("unsupported Replay option")
    options = {key: body.get(key, defaults[key])
               for key in ("concurrency", "timeout_seconds", "max_interactions")}
    for key in ("concurrency", "max_interactions"):
        if type(options[key]) is not int or not 0 <= options[key] <= 2**53 - 1:
            raise ValueError(f"{key} must be a non-negative safe integer (0 means unlimited)")
    timeout = options["timeout_seconds"]
    if type(timeout) is not int or not 0 <= timeout <= 2**53 - 1:
        raise ValueError("timeout_seconds must be a non-negative safe integer (0 means unlimited)")
    return options

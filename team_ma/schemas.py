"""Connection validation and canonical hashes; credentials are opaque references."""

from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import urlsplit

from teamEvolver.managed_agents.client import validate_url
from teamEvolver.security.agent_principal import normalize_user_id

MA_BASE_URLS = {
    "volcengine-managed-agents": "https://ark.cn-beijing.volces.com/api/v3",
    "byteplus-managed-agents": "https://ark.ap-southeast.bytepluses.com/api/v3",
}
DEFAULTS = {
    "provider": "volcengine-managed-agents", "ma_base_url": MA_BASE_URLS["volcengine-managed-agents"],
    "team_evolver_url": "http://127.0.0.1:52010", "user_tag_prefix": "te-user:",
    "poll_interval_seconds": 60, "sync_interval_seconds": 30, "vault_ids": [],
    "replay_enabled": True, "replay_environment_id": "", "replay_vault_ids": [], "runtime_binding": {},
    "replay_readonly_mcp": {},
    "replay_model_secret_refs": {}, "replay_model_id": "",
    "prompt_evolution_enabled": False,
    "default_user_id": "",
    "environment_id": "",
}
BYOK_SECRET_PURPOSE = "ma-replay-model-byok"
BYOK_MA_ORIGIN = "https://ark.cn-beijing.volces.com/api/v3"
BYOK_MODEL_URL = "https://ark-cn-beijing.bytedance.net/api/v3/responses"
FIELDS = set(DEFAULTS) | {"display_name", "entry_agent_id", "environment_id", "default_user_id",
                         "ma_secret_ref", "tenant_token_ref", "replay_isolation", "enabled"}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def unpack(value):
    return json.loads(value) if isinstance(value, str) else value


class MAConflict(ValueError):
    pass


def validate_config(raw):
    if set(raw) - FIELDS:
        raise ValueError("Unknown MA connection fields: " + ", ".join(sorted(set(raw) - FIELDS)))
    result = {**DEFAULTS, **raw}
    if not isinstance(result["provider"], str) or result["provider"] not in MA_BASE_URLS:
        raise ValueError("Unsupported MA provider")
    result["ma_base_url"] = raw.get("ma_base_url", MA_BASE_URLS[result["provider"]])
    for key in ("display_name", "entry_agent_id",
                "ma_secret_ref", "tenant_token_ref"):
        if not isinstance(result.get(key), str) or not result[key].strip() or len(result[key]) > 200:
            raise ValueError(f"{key} is required (1–200 characters)")
        result[key] = result[key].strip()
    if not isinstance(result["environment_id"], str) or len(result["environment_id"]) > 200:
        raise ValueError("environment_id must be a string of at most 200 characters")
    result["environment_id"] = result["environment_id"].strip()
    result["ma_base_url"] = validate_url(result["ma_base_url"])
    model = result["replay_model_id"]
    if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{0,200}", model):
        raise ValueError("Invalid replay_model_id")
    refs = result["replay_model_secret_refs"]
    if (not isinstance(refs, dict) or len(refs) > 50 or any(
        not isinstance(ep, str) or not re.fullmatch(r"ep-[a-z0-9-]{1,100}", ep)
        or not isinstance(ref, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", ref)
        for ep, ref in refs.items()
    )):
        raise ValueError("Invalid replay_model_secret_refs")
    if refs and result["ma_base_url"] != BYOK_MA_ORIGIN:
        raise ValueError("Replay model BYOK requires the supported MA API origin")
    if not isinstance(result["default_user_id"], str) or len(result["default_user_id"]) > 200:
        raise ValueError("default_user_id must be a string of at most 200 characters")
    result["default_user_id"] = result["default_user_id"].strip()
    if result["default_user_id"]:
        result["default_user_id"] = normalize_user_id(result["default_user_id"])
    target = urlsplit(result["team_evolver_url"])
    if target.scheme not in {"http", "https"} or not target.hostname or target.username or target.password:
        raise ValueError("Invalid team_evolver_url")
    if target.query or target.fragment:
        raise ValueError("team_evolver_url cannot contain query or fragment")
    for key in ("poll_interval_seconds", "sync_interval_seconds"):
        if type(result[key]) is not int or not 15 <= result[key] <= 86400:
            raise ValueError(f"{key} must be 15–86400")
    for key in ("vault_ids", "replay_vault_ids"):
        if not isinstance(result[key], list) or any(not isinstance(v, str) or not v for v in result[key]):
            raise ValueError(f"{key} must be a list of IDs")
    if any(type(result.get(key, True)) is not bool
           for key in ("replay_enabled", "prompt_evolution_enabled", "enabled")):
        raise ValueError("replay_enabled, prompt_evolution_enabled and enabled must be boolean")
    if not isinstance(result["user_tag_prefix"], str) or not 1 <= len(result["user_tag_prefix"]) <= 100:
        raise ValueError("user_tag_prefix must contain 1–100 characters")
    if not isinstance(result["replay_environment_id"], str) or len(result["replay_environment_id"]) > 200:
        raise ValueError("Invalid replay_environment_id")
    if not isinstance(result["runtime_binding"], dict):
        raise ValueError("runtime_binding must be an object")
    readonly = result["replay_readonly_mcp"]
    if (not isinstance(readonly, dict) or len(readonly) > 50
            or any(not isinstance(key, str) or len(key) != 64
                   or not isinstance(names, list) or len(names) > 100
                   or any(not isinstance(name, str) or not name or len(name) > 200 for name in names)
                   for key, names in readonly.items())):
        raise ValueError("replay_readonly_mcp must map exact server snapshot hashes to read-only tool names")
    isolation = result.get("replay_isolation") or {}
    if (not isinstance(isolation, dict) or set(isolation) - {"mcp", "custom_tools", "vaults"}
            or any(type(v) is not bool for v in isolation.values())):
        raise ValueError("Invalid replay_isolation")
    return result


def target_fingerprint(config):
    return digest([config["ma_base_url"], config["entry_agent_id"]])


def public_config(config):
    return {**{k: v for k, v in config.items() if k not in {
                "ma_secret_ref", "tenant_token_ref", "replay_model_secret_refs"}},
            "replay_byok_model_ids": sorted(config.get("replay_model_secret_refs") or {}),
            "ma_credential_configured": bool(config.get("ma_secret_ref")),
            "tenant_credential_configured": bool(config.get("tenant_token_ref"))}

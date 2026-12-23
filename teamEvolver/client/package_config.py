"""Connection defaults supplied by a tenant onboarding Skill package."""

import re
import sys
from pathlib import Path

from .local import ClientError, connection_profiles, normalized_url, profile_key, read_json


def bundled_connection(entry):
    value = read_json(Path(entry).resolve().with_name("connection.json"))
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ClientError("无法读取租户接入包的配置。")
    url, tenant, key, pin = (value.get(k, "") for k in ("url", "tenant", "key", "fingerprint"))
    if (not all(isinstance(v, str) for v in (url, tenant, key, pin))
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", tenant)
            or not re.fullmatch(r"tevt_[A-Za-z0-9_-]+", key)
            or (pin and not re.fullmatch(r"[0-9a-f]{64}", pin))):
        raise ClientError("租户接入包的配置不完整。")
    return {**value, "url": normalized_url(url)}


def configure_connection(args):
    if not getattr(args, "onboarding_bundle", None):
        args.onboarding_bundle = bundled_connection(sys.argv[0]) if Path(sys.argv[0]).suffix == ".pyz" else None
    bundle = args.onboarding_bundle
    if not bundle:
        return
    profiles = {item["profile"]: item for item in connection_profiles()}
    current = profiles.get(args.profile)

    def same_target(item):
        return (item.get("url"), item.get("tenant")) == (bundle["url"], bundle["tenant"])

    if current and not same_target(current):
        matching = next((name for name, item in profiles.items() if same_target(item)), None)
        if matching:
            args.profile = matching
            return
        base = bundle["tenant"].replace(".", "-")[:36]
        candidate, n = base, 2
        while candidate in profiles or (profile_key(candidate) / "config.json").exists():
            candidate = f"{base[:34]}-{n}"
            n += 1
        args.profile = candidate


def prefill(args, previous):
    return getattr(args, "onboarding_bundle", None) if not previous else None


def member_package(args, connection):
    bundle = getattr(args, "onboarding_bundle", None)
    if bundle and (not connection.get("url") or
                   (connection.get("url"), connection.get("tenant")) == (bundle["url"], bundle["tenant"])):
        return bundle
    return None

"""MA Agent configuration used in isolated replay branches."""
import copy

from ..hooks import ReplayUnsupported


def agent_config(value):
    return {k: copy.deepcopy(v) for k, v in value.items()
            if k not in {"id", "type", "version", "created_at", "updated_at", "overridden_fields", "scene"}}


def routing_members(record, graph, plan):
    """Require the same source identities and mounted members as the reviewed plan."""
    versions = record.get("live_skill_versions") or {}
    if plan["connection_id"] != record["connection_id"] or not versions:
        raise ReplayUnsupported("MA routing merge requires the frozen live graph of its own connection")
    recipients = set()
    for route in plan["routes"]:
        ident = route["skill_id"]
        mounted = {agent for agent, value in graph["agents"].items()
                   if any(ref.get("skill_id") == ident for ref in value.get("skills") or [])}
        if versions.get(ident) != route["version"] or mounted != route["member_versions"].keys():
            raise ReplayUnsupported("MA routing merge source version or membership changed before replay")
        recipients.update(mounted)
    return recipients


def routing_refs(skills, member, plan, recipient_ids, replacement):
    selected = {route["skill_id"] for route in plan["routes"]}
    return [s for s in skills if s.get("skill_id") not in selected] + (
        [replacement] if member in recipient_ids else []
    )


def same_environment(actual, desired):
    # MA omits explicitly cleared TOS in GET readback. No other execution
    # field is normalized, and any inherited output destination still fails.
    def normalized(config):
        return {k: v for k, v in config.items() if k != "tos" or v is not None}
    return isinstance(actual, dict) and normalized(actual) == normalized(desired)

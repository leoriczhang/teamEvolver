"""MA collaboration configuration shared by discovery, publication and replay."""


def member_refs(agent, *, entry):
    """Return native member records; updating one updates the owning config."""
    config = agent.get("multiagent") or {}
    if config.get("type") == "multiagent_20261001":
        subagents = config.get("subagents") or {}
        return (subagents.get("predefined_agents") or []) if subagents.get("type") == "enabled" else []
    # A coordinator used as a member contributes its Skills, but is a leaf.
    return (config.get("agents") or []) if entry else []


def split_member_config(config):
    """Separate references from settings for expanded Session readback checks."""
    rest = dict(config)
    if rest.get("type") == "multiagent_20261001" and isinstance(rest.get("subagents"), dict):
        container = rest["subagents"] = dict(rest["subagents"])
        refs = container.pop("predefined_agents", [])
    else:
        refs = rest.pop("agents", [])
    return rest, refs or []

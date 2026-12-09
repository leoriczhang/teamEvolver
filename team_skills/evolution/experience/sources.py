"""Version evidence for automatic experience extraction."""

from session_ingestion.skill_versions import session_skill_versions

CURRENT_SKILL_POLICY = "current-skill-version"


def on_current_skill(session, head):
    """Require the archived version of the exact current resource, even on retry."""
    name, version = head["name"], str(head["version"])
    native_id = head.get("skill_id")
    connection = head.get("connection_id") or ""
    runtime = session.get("runtime") or {}
    context = session.get("runtime_context") or {}
    if (runtime.get("connection_id") or context.get("connection_id") or "") != connection:
        return False
    if not native_id or version == "0":
        return False
    refs = session.get("_experience_skill_versions")
    if not refs:
        refs = [row for row in session_skill_versions(session, {native_id: name}) if row["usage"] == "used"]
    matching = [r for r in refs if r.get("skill_id") == native_id or r.get("name") == name]
    return bool(matching) and all(
        r.get("skill_id") == native_id and str(r.get("version")) == version for r in matching
    )

"""Publication routing uses primary Session identities and existing Skill bindings."""
import pytest

from team_ma.skill_store import CloudSnapshot
from team_skills.library.repository import SkillMutationConflict


def snapshot(*, selected="", disabled=False, binding=None):
    connections = [
        {"connection_id": "source", "enabled": not disabled, "config": {"entry_agent_id": "current-root"}},
        {"connection_id": "other", "enabled": True, "config": {"entry_agent_id": "other-root"}},
    ]
    return CloudSnapshot(None, "tenant", connections, {
        "notes": {"connection": connections[0], "record": binding},
    } if binding else {}, selected)


def detail(*sources):
    return {"session_ids": [s[0] for s in sources], "execution_provenance": [
        {"session_id": session, "connection_id": connection, "entry_agent_id": agent}
        for session, connection, agent in sources
    ]}


@pytest.mark.parametrize("source,error", [
    (detail(("a", "source", "root"), ("b", "other", "other-root")), "span MA connections"),
    (detail(("a", "missing", "root")), "unavailable"),
    (detail(("a", "source", "")), "incomplete"),
    ({"session_ids": ["a"], "execution_provenance": [
        {"session_id": "background", "connection_id": "other", "entry_agent_id": "other-root"},
    ]}, "unavailable"),
    ({}, "Choose one MA connection"),
])
def test_invalid_source_fails_before_acceptance(source, error):
    with pytest.raises(SkillMutationConflict, match=error):
        snapshot().candidate_target("notes", source)


def test_disabled_source_cannot_fall_back_to_another_connection():
    with pytest.raises(SkillMutationConflict, match="unavailable"):
        snapshot(disabled=True).candidate_target("notes", detail(("a", "source", "root")))


def test_explicit_connection_selects_only_its_source_agents():
    target = snapshot(selected="source").candidate_target(
        "notes", detail(("a", "source", "old-root"), ("b", "other", "other-root")),
    )
    assert target == {"connection_id": "source", "agent_ids": ["old-root"], "source_session_ids": ["a"]}


def test_explicit_connection_cannot_redirect_unrelated_source():
    with pytest.raises(SkillMutationConflict, match="differs"):
        snapshot(selected="other").candidate_target("notes", detail(("a", "source", "root")))


def test_existing_skill_keeps_its_binding_and_member_selection():
    target = snapshot(binding={"id": "skill", "agents": ["root"], "desired_agents": ["member"]}).candidate_target(
        "notes", {**detail(("a", "other", "other-root")), "baseline_identity": {"connection_id": "source"}},
    )
    assert target["connection_id"] == "source"
    assert target["agent_ids"] == ["member"]


def test_explicitly_empty_existing_members_are_not_replaced_from_sources():
    with pytest.raises(SkillMutationConflict, match="at least one MA member"):
        snapshot(binding={"id": "skill", "agents": [], "desired_agents": []}).candidate_target(
            "notes", detail(("a", "source", "root")),
        )

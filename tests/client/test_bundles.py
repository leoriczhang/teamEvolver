import base64
import time
from unittest.mock import Mock

import pytest

from team_skills.library.bundle import bundle_tree_sha256
from teamEvolver.client import bundles
from teamEvolver.client.local import ClientError, atomic_json, profile_key
from teamEvolver.client.transcripts import Turn


def bundle(files, *, version=1):
    return {"name": "workflow", "skill_id": "skill-01", "version": version, "tree_sha256": bundle_tree_sha256(files),
            "files": [{"path": k, "content_b64": base64.b64encode(v).decode()} for k, v in files.items()]}


def test_install_never_overwrites_unmanaged_and_requires_verified_bytes(tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    root = tmp_path / "skills"
    existing = root / "workflow"
    existing.mkdir(parents=True)
    (existing / "SKILL.md").write_text("handwritten")
    with pytest.raises(ClientError, match="unmanaged"):
        bundles.install("default", root, [bundle({"SKILL.md": b"published"})])
    root = tmp_path / "other"
    invalid = bundle({"SKILL.md": b"published"})
    invalid["tree_sha256"] = "no"
    with pytest.raises(ClientError, match="hash mismatch"):
        bundles.install("default", root, [invalid])
    assert not root.exists()


def test_observed_skill_version_needs_matching_read_and_no_silent_update(tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    root = tmp_path / "skills"
    path = root / "workflow" / "SKILL.md"
    v1 = bundle({"SKILL.md": b"version 1\n", "references/check.md": b"check"})
    assert bundles.install("default", root, [v1], preview=True)[0]["state"] == "planned"
    assert not path.exists()
    assert bundles.install("default", root, [v1])[0]["state"] == "installed"
    assert bundles.install("default", root, [v1])[0]["state"] == "unchanged"
    lookup = bundles.skill_observer("default")
    turn = Turn("t1", time.time() + 1, str(tmp_path))
    assert lookup(turn, "Read", {"file_path": str(path)}, "     1\tversion 1")["version"] == 1
    assert "version" not in lookup(turn, "Read", {"file_path": str(path)}, "part of SKILL.md")
    assert lookup(turn, "Bash", {"command": f"echo {path}"}, "version 1") is None
    path.write_text("edited")
    with pytest.raises(ClientError, match="locally changed"):
        bundles.install("default", root, [bundle({"SKILL.md": b"version 2"}, version=2)])
    assert path.read_text() == "edited"


def test_invalid_bundle_path_is_rejected_before_writing():
    malformed = {"files": [{"path": "../outside", "content_b64": "YQ=="}]}
    with pytest.raises(ClientError, match="Invalid file path"):
        bundles.unpack(malformed)


def test_two_connections_can_sync_same_skill_but_not_share_a_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    first, second = tmp_path / "one", tmp_path / "two"
    for profile in ("default", "other"):
        atomic_json(profile_key(profile) / "config.json", {"user_id": "alice"})
    bundles.install("default", first, [bundle({"SKILL.md": b"First"})])
    v2 = bundle({"SKILL.md": b"Second"}, version=2)
    with pytest.raises(ClientError, match="目录已由连接 default 使用"):
        bundles.install("other", first, [v2])
    bundles.install("other", second, [v2])
    assert (first / "workflow" / "SKILL.md").read_text() == "First"
    assert (second / "workflow" / "SKILL.md").read_text() == "Second"


@pytest.mark.parametrize("cause", [{"reason": "deleted"}, {"reason": "merged", "target": "delivery"}])
def test_full_sync_retires_only_explicit_matching_receipts(tmp_path, monkeypatch, cause):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    root = tmp_path / "skills"
    original = bundle({"SKILL.md": b"published"})
    bundles.install("default", root, [original])
    row = {"name": "workflow", "skill_id": original["skill_id"], "version": 2, **cause}
    tombstone = [row]
    path = root / "workflow" / "SKILL.md"
    bundles.install("default", root, [])
    assert path.exists()
    for mismatch in ({"skill_id": "different"}, {"version": 1}, {"reason": "unknown"}):
        assert not bundles.install("default", root, [], retired=[row | mismatch])
        assert path.exists()
    assert bundles.install("default", root, [], retired=tombstone, preview=True)[0]["state"] == "would_retire"
    path.write_text("my local edit")
    assert bundles.install("default", root, [], retired=tombstone)[0]["state"] == "locally_modified"
    assert path.read_text() == "my local edit"
    path.write_bytes(b"published")
    assert bundles.install("default", root, [], retired=tombstone)[0]["state"] == "retired"
    assert not path.parent.exists()
    path.parent.mkdir()
    path.write_text("now unmanaged")
    assert not bundles.install("default", root, [], retired=tombstone)
    assert path.read_text() == "now unmanaged"


def test_new_client_handles_old_manifest_without_inferring_deletion(tmp_path, monkeypatch):
    from teamEvolver.client.local import atomic_json, profile_key

    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    atomic_json(profile_key("default") / "config.json", {"user_id": "alice"})
    root = tmp_path / "skills"
    item = bundle({"SKILL.md": b"approved"})
    bundles.install("default", root, [item])
    api = Mock()
    api.request.return_value = (200, {}, {"skills": []})
    assert bundles.fetch(api, "default", root) == []
    assert (root / "workflow").is_dir()
    api.request.return_value = (200, {}, {"skills": [], "retired_by_merge": [{
        "skill_id": item["skill_id"], "version": 2, "name": "workflow", "target": "successor"}]})
    assert bundles.fetch(api, "default", root)[0]["state"] == "retired"
    assert not (root / "workflow").exists()


def test_entrypoint_install_replaces_previous_te_connect_copy_only(tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    root = tmp_path / "trae-skills"
    old = root / "te-connect"
    old.mkdir(parents=True)
    (old / "SKILL.md").write_text("---\nname: te-connect\ndescription: old\n---\n", encoding="utf-8")
    installed = bundles.install_entrypoint("default", "trae", root)
    assert installed[0]["state"] == "installed"
    assert "Proactive Session reporting" in (old / "SKILL.md").read_text(encoding="utf-8")
    other = root / "te-connect-manual" / "te-connect"
    other.mkdir(parents=True)
    (other / "SKILL.md").write_text("---\nname: workflow\n---\n", encoding="utf-8")
    with pytest.raises(ClientError, match="unmanaged"):
        bundles.install_entrypoint("default", "trae", root / "te-connect-manual")


def test_installed_skills_lists_verified_team_skills_except_entrypoint(tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "client"))
    root = tmp_path / "trae-skills"
    bundles.install_entrypoint("default", "trae", root)
    bundles.install("default", root, [bundle({"SKILL.md": b"version 1\n"})])
    listed = bundles.installed_skills("default")
    assert listed == [{
        "name": "workflow", "version": 1, "skill_id": "skill-01",
        "path": str((root / "workflow").resolve()),
    }]
    (root / "workflow" / "SKILL.md").write_text("locally edited", encoding="utf-8")
    assert bundles.installed_skills("default") == []

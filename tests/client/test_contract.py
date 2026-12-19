import importlib.util
import re
import subprocess
import sys
from zipfile import ZipFile

from teamEvolver.client.operations import ACTIONS
from tests.support.paths import REPO_ROOT


def test_named_operations_reference_real_composed_routes():
    spec = importlib.util.spec_from_file_location("te_routes", REPO_ROOT / "scripts/docs_endpoint_index.py")
    index = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(index)
    paths = [(verb, re.compile(re.sub(r"\\\{[^}]*\\\}", r"[^/]+", re.escape(path)) + "$"))
             for verb, path, _ in index.composed_routes()]
    missing = [(domain, name) for domain, commands in ACTIONS.items() for name, action in commands.items()
               if not any(verb == action.verb and regex.fullmatch(action.path.format(id="x")) for verb, regex in paths)]
    assert not missing


def test_standalone_archive_contains_entrypoint_and_uses_no_installed_server(tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "state"))
    archive = tmp_path / "te.pyz"
    subprocess.run([sys.executable, str(REPO_ROOT / "scripts/te_client_zipapp.py"), str(archive)], check=True)
    result = subprocess.run([sys.executable, "-S", str(archive), "skills", "install-entrypoint", "--runtime",
                             "claude-code", "--dest", str(tmp_path / "skills")], cwd=tmp_path, check=True,
                            capture_output=True, text=True)
    assert '"state": "installed"' in result.stdout
    assert (tmp_path / "skills/te-connect/references/operations.md").is_file()
    assert (tmp_path / "skills/te-connect/scripts/te.pyz").read_bytes() == archive.read_bytes()


def test_skill_zip_is_self_contained(tmp_path):
    archive, skill = tmp_path / "te.pyz", tmp_path / "te-connect.zip"
    subprocess.run([sys.executable, str(REPO_ROOT / "scripts/te_client_zipapp.py"), str(archive),
                    "--skill-zip", str(skill)], check=True)
    with ZipFile(skill) as bundle:
        bundle.extractall(tmp_path / "installed")
    root = tmp_path / "installed" / "te-connect"
    assert (root / "references" / "setup.md").is_file()
    args = [sys.executable, "-S", str(root / "scripts" / "te.pyz"), "setup", "--help"]
    result = subprocess.run(args, check=True, capture_output=True, text=True, cwd=tmp_path)
    assert "--project" in result.stdout
    result = subprocess.run(args[:-2] + ["capture", "enable", "--help"], check=True, capture_output=True,
                            text=True, cwd=tmp_path)
    assert all(flag in result.stdout for flag in ("--project", "--runtime", "--tenant"))


def test_public_zip_has_no_deployment_configuration(tmp_path, monkeypatch):
    import json

    archive, skill = tmp_path / "te.pyz", tmp_path / "te-connect.zip"
    subprocess.run([sys.executable, str(REPO_ROOT / "scripts/te_client_zipapp.py"), str(archive),
                    "--skill-zip", str(skill)], check=True)
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "state"))
    license_text = (REPO_ROOT / "LICENSE").read_bytes()
    with ZipFile(archive) as bundle:
        assert bundle.read("LICENSE.txt") == license_text
        assert not any(name.endswith((".json", ".pem", ".crt", ".key", ".env")) for name in bundle.namelist())
    with ZipFile(skill) as bundle:
        assert bundle.read("te-connect/LICENSE.txt") == license_text
        assert bundle.read("te-connect/scripts/te.pyz") == archive.read_bytes()
        assert not any(name.endswith((".json", ".pem", ".crt", ".key", ".env")) for name in bundle.namelist())
    args = [sys.executable, "-S", str(archive), "onboard"]
    result = subprocess.run(args, check=True, capture_output=True, text=True, cwd=tmp_path)
    plan = json.loads(result.stdout)
    assert plan["state"] == "needs_target" and plan["missing"] == ["url", "tenant"]
    result = subprocess.run(args + ["--url", "http://[bad", "--tenant", "pilot"],
                            check=True, capture_output=True, text=True, cwd=tmp_path)
    plan = json.loads(result.stdout)
    assert plan["state"] == "invalid_target" and plan["issue_code"] == "INVALID_URL"
    assert "setup_command" not in plan and not (tmp_path / "state").exists()

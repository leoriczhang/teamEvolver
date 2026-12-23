import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from teamEvolver.client import capture
from teamEvolver.client.local import atomic_json, authorize_project, profile_key
from tests.support.client import write_jsonl
from tests.support.paths import REPO_ROOT


@pytest.fixture
def signed_channel(tmp_path):
    python = os.environ.get("TE_TEST_TUF_PYTHON", sys.executable)
    deps = subprocess.run([python, "-I", "-c", "import tuf, cryptography"], capture_output=True)
    if deps.returncode:
        pytest.skip("Set TE_TEST_TUF_PYTHON to an interpreter with the TUF update requirements")
    repo, keys = tmp_path / "public", tmp_path / "signing"
    repo.mkdir()
    ingest = {"accepting": False, "attempts": []}

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            ingest["attempts"].append(json.loads(body))
            self.send_response(202 if ingest["accepting"] else 503)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ingestion_id":"signed-update-receipt"}' if ingest["accepting"] else b"{}")

    with ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=repo)) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        publisher = [python, "-m", "scripts.te_client_tuf", "--repository", str(repo), "--keys", str(keys)]
        run(*publisher, "init", cwd=REPO_ROOT)
        yield python, repo, keys, publisher, f"http://127.0.0.1:{server.server_port}", ingest
        server.shutdown()
        thread.join()


def run(*args, check=True, cwd=None):
    return subprocess.run([str(arg) for arg in args], check=check, cwd=cwd, capture_output=True, text=True, timeout=30)


def make_client(tmp_path, version):
    output = tmp_path / f"te-{version}.pyz"
    run(sys.executable, REPO_ROOT / "scripts/te_client_zipapp.py", output, "--release", version)
    if version > 1:
        stage = tmp_path / "numbered.pyz"
        with ZipFile(output) as original, ZipFile(stage, "w", compression=ZIP_DEFLATED) as target:
            for name in original.namelist():
                content = original.read(name)
                if name == "teamEvolver/client/skill/SKILL.md":
                    content += f"\nRelease {version} documentation.\n".encode()
                if name == "teamEvolver/client/skill/references/setup.md":
                    content += f"\nRelease {version} reference.\n".encode()
                target.writestr(name, content)
        stage.replace(output)
    return output


def cli(archive, *args, check=True):
    return run(sys.executable, "-I", archive, *args, check=check)


def json_cli(archive, *args):
    return json.loads(cli(archive, *args).stdout)


def enroll(seed, channel, *, digest=None):
    python, repo, _keys, _publisher, url, _ingest = channel
    trusted = repo / "metadata/1.root.json"
    return cli(seed, "update", "enable", "--repository", url, "--root", trusted,
               "--root-sha256", digest or hashlib.sha256(trusted.read_bytes()).hexdigest(),
               "--verifier-python", python, check=digest is None)


def publish(channel, archive, version):
    return run(*channel[3], "publish", "--archive", archive, "--release", version, cwd=REPO_ROOT)


def until(predicate):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("Expected update state did not appear")


def test_scheduled_update_restarts_worker_and_resumes_pending_upload(signed_channel, tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "local"))
    seed, new = (make_client(tmp_path, version) for version in (1, 2))
    _, _, _, _, url, ingest = signed_channel
    profile = profile_key("default")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    cfg = {"url": url, "tenant": "team", "user_id": "agent", "transcript_roots": {"codex": str(workspace)}}
    atomic_json(profile / "config.json", cfg)
    atomic_json(profile / "credential.json", {"token": "test-token"})
    authorize_project("default", workspace, True)
    transcript = workspace / "job.jsonl"
    start = time.time() + 0.01
    write_jsonl(transcript, [
        {"type": "session_meta", "payload": {"id": "job", "cwd": str(workspace)}},
        {"type": "event_msg", "timestamp": start, "payload": {"type": "task_started", "turn_id": "turn"}},
        {"type": "event_msg", "timestamp": start, "payload": {"type": "user_message", "message": "Run a check"}},
        {"type": "event_msg", "timestamp": start,
         "payload": {"type": "task_complete", "turn_id": "turn", "last_agent_message": "Done"}},
    ])
    assert capture.enqueue("default", "codex", {"session_id": "job", "cwd": str(workspace),
                           "transcript_path": str(transcript), "hook_event_name": "SessionEnd"})
    config_before, credential_before = [(profile / path).read_bytes() for path in ("config.json", "credential.json")]
    managed = tmp_path / "managed"
    cli(seed, "skills", "install-entrypoint", "--runtime", "codex", "--dest", managed)
    edited = tmp_path / "edited"
    cli(seed, "skills", "install-entrypoint", "--runtime", "codex", "--dest", edited)
    note = edited / "te-connect/SKILL.md"
    note.write_text(note.read_text() + "\nLocal edit.\n")

    worker = subprocess.Popen([sys.executable, "-I", str(seed), "capture", "run", "--interval", "2"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        until(lambda: bool(ingest["attempts"]))
        assert list((profile / "capture-inbox").glob("*.json"))
        publish(signed_channel, new, 2)
        enroll(seed, signed_channel)
        receipt = profile / "capture-status.json"
        until(lambda: receipt.exists() and json.loads(receipt.read_text())["client_release"] == 2)
        until(lambda: json_cli(seed, "update", "status")["managed_skills"] == {
            "updated": 0, "skipped": 0, "deferred": 1,
        })
        assert worker.poll() is None
        assert json_cli(managed / "te-connect/scripts/te.pyz", "status")["client_update"]["active_release"] == 2
        assert list((profile / "capture-inbox").glob("*.json"))

        ingest["accepting"] = True
        until(lambda: bool(list((profile / "capture-cursors").glob("*.json"))))
        recent = json_cli(seed, "capture", "recent")
        assert recent["receipts"][0]["ingestion_id"] == "signed-update-receipt"
        assert ingest["attempts"][0] == ingest["attempts"][-1]
        sync = json_cli(seed, "update", "check")["managed_skills"]
        assert (sync["updated"], sync["skipped"], sync["deferred"]) == (1, 1, 0)
        assert list(sync["skipped_paths"]) == [str(edited / "te-connect")]
        assert "Release 2 documentation." in (managed / "te-connect/SKILL.md").read_text()
        assert note.read_text().endswith("Local edit.\n")
        assert [(profile / path).read_bytes() for path in ("config.json", "credential.json")] == [
            config_before, credential_before,
        ]

        rolled_back = json_cli(seed, "update", "rollback")
        assert (rolled_back["active_release"], rolled_back["highest_release"]) == (1, 2)
        unchanged = json_cli(seed, "update", "check")
        assert unchanged["active_release"] == 1 and unchanged["result"] == "SKIPPED_ROLLED_BACK_RELEASE"
        until(lambda: json.loads(receipt.read_text())["client_release"] == 1)
        assert not json_cli(seed, "update", "disable")["enabled"]
    finally:
        worker.terminate()
        worker.wait(timeout=10)


def test_current_release_recovers_stale_codex_copy_without_overwriting_edits(signed_channel, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "local"))
    seed, new = (make_client(tmp_path, version) for version in (1, 2))
    codex = tmp_path / ".agents/skills"
    claude = tmp_path / ".claude/skills"
    profile = profile_key("default")
    atomic_json(profile / "config.json", {"user_id": "agent", "runtimes": ["codex", "claude-code"]})
    for root in (codex, claude):
        cli(seed, "skills", "install-entrypoint", "--runtime", "codex", "--dest", root)
    # Codex copied the distributed ZIP, including its LICENSE.txt, while the local
    # index was lost. Claude has a real local edit; neither should be guessed from a filename.
    codex_note = codex / "te-connect/SKILL.md"
    old_doc = codex_note.read_bytes()
    (codex / "te-connect/LICENSE.txt").write_bytes((REPO_ROOT / "LICENSE").read_bytes())
    claude_note = claude / "te-connect/SKILL.md"
    claude_note.write_bytes(old_doc + b"\nPersonal note.\n")
    (profile / "skills.json").unlink()
    enroll(seed, signed_channel)
    publish(signed_channel, new, 2)
    first = json_cli(seed, "update", "check")
    assert first["active_release"] == 2 and first["managed_skills"]["updated"] == 1
    assert "Release 2 documentation." in codex_note.read_text()
    assert "Release 2 reference." in (codex / "te-connect/references/setup.md").read_text()
    assert (codex / "te-connect/LICENSE.txt").is_file()
    assert claude_note.read_bytes().endswith(b"Personal note.\n")
    assert list(first["managed_skills"]["skipped_paths"]) == [str(claude / "te-connect")]

    # A stale copy is restored after the binary was already updated, leaving an out-of-date index.
    codex_note.write_bytes(old_doc)
    current = json_cli(seed, "update", "check")
    assert current["result"] == "CURRENT" and current["managed_skills"]["updated"] == 1
    assert "Release 2 documentation." in codex_note.read_text()
    assert claude_note.read_bytes().endswith(b"Personal note.\n")


def test_rejects_untrusted_metadata_tampered_payload_and_failed_startup(signed_channel, tmp_path, monkeypatch):
    monkeypatch.setenv("TEAMEVOLVER_CLIENT_HOME", str(tmp_path / "local"))
    seed, new = (make_client(tmp_path, version) for version in (1, 2))
    python, repo, keys, _, _, _ = signed_channel
    assert enroll(seed, signed_channel, digest="0" * 64).returncode == 1
    assert not json_cli(seed, "update", "status")["enabled"]
    enroll(seed, signed_channel)
    publish(signed_channel, new, 2)
    timestamp = repo / "metadata/timestamp.json"
    signed = timestamp.read_bytes()
    unsigned = json.loads(signed)
    unsigned["signed"]["version"] += 1
    timestamp.write_text(json.dumps(unsigned))
    assert cli(seed, "update", "check", check=False).returncode == 1
    assert json_cli(seed, "update", "status")["active_release"] == 1
    timestamp.write_bytes(signed)

    target = next((repo / "targets").iterdir())
    target.write_bytes(b"x" + new.read_bytes()[1:])
    assert cli(seed, "update", "check", check=False).returncode == 1
    assert json_cli(seed, "update", "status")["result"] == "TUF_LengthOrHashMismatchError"
    target.write_bytes(new.read_bytes())
    assert json_cli(seed, "update", "check")["active_release"] == 2

    # Deliberately sign a release whose embedded number differs, bypassing the publisher's probe.
    run(python, "-c", "from scripts.te_client_tuf import _publish; from pathlib import Path; import sys; "
        "_publish(*(Path(s) for s in sys.argv[1:]), 3)", repo, keys, new, cwd=REPO_ROOT)
    assert cli(seed, "update", "check", check=False).returncode == 1
    status = json_cli(seed, "update", "status")
    assert status["active_release"] == 2 and status["result"] == "FAILED_STARTUP_CHECK"

    # A valid, previously signed timestamp cannot roll the metadata cache backwards.
    timestamp.write_bytes(signed)
    assert cli(seed, "update", "check", check=False).returncode == 1
    assert json_cli(seed, "update", "status")["result"] == "TUF_BadVersionNumberError"
